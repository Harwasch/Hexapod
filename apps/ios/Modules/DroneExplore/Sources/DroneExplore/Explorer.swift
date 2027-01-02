import DroneKit
import Foundation

private struct Checkpoint: Codable {
  let version: Int
  let launch: Pose
  let space: ScanSpace
  let sightings: [Key: Sight]
  let visited: [Point]
  let detail: Detail?
}

private struct Closed: FreeSpace {
  func freeTravel(from: Point, along: Point, halfExtents: Point, limit: Double) -> Double { 0 }
}

/// A new station commits the battery to a round trip over the checked
/// detour, including turns and gimbal sweeps. The reserve is separate.
struct FlightBudget {
  // The guard needs time for the inspection and the descent itself.
  static let touchdown = 14.0 + 6

  static func travel(from start: Point, path: [Point]) -> Double {
    var last = start
    var seconds = 0.0
    for node in path {
      seconds += (node - last).length / 0.22 + 2
      last = node
    }
    return seconds
  }

  static func canSurvey(remaining: Double, returnSeconds: Double, detour: Double) -> Bool {
    remaining >= returnSeconds + 50 + 2 * detour
  }
}

/// A tour can go on proposing views that none can be flown, for as long as the battery lasts. Without
/// a new picture or a real move for this long, the room is as done as it will get.
struct Standstill {
  static let limit = 40.0
  private var place: Point?
  private var pictures = 0
  private var since = 0.0

  mutating func lasts(at p: Point, pictures count: Int, now: Double) -> Bool {
    if let place, (p - place).length < 0.3, count == pictures { return now - since > Self.limit }
    (place, pictures, since) = (p, count, now)
    return false
  }
}

public actor DroneExplorer: DroneExploring {
  private var pass: WidePass?
  private var plan: MissionPlan?
  private var routeHome = [Point]()
  private var exhaustion = Double.infinity
  private var lastOrder: UInt64?
  private var room: RoomFlight?
  /// Simulation only. Wall names are relative to the launch heading.
  public var roomHint: String? { room?.revised?.hint }
  private var survey: Survey?
  private var profile: DroneProfile?
  private var launch: Pose?
  private var home = Point.zero
  private var path: [Point] = []
  private var visited: [Point] = []
  private var target: Viewpoint?
  private var pitches: [Double] = []
  private var sweep = 0.0
  private var previousYaw: Double?
  private var aligned = false
  private var returnReason: String?
  private var routeIssue: String?
  private var searchReason: String?
  private var deferredStations = [(position: Point, node: Point?, until: Double)]()
  private var turnOnly = false
  private var attemptedLeg = false
  private var blockedLeg: BlockedLeg?

  private struct BlockedLeg {
    let goal: Point
    let node: Point?
    let since: Double
    var last: Double
    var picture: Double
  }
  private var searchUntil = 0.0
  private var searchPicture = -Double.infinity
  private var returning = false, landing = false
  private var mandatoryReturn = false
  private var pendingLanding = false
  private var padWaitReason: String?
  private var nextProbe = -Double.infinity
  private var rescanUntil = 0.0
  private var air = AirSurvey()
  private var measuredAt = -Double.infinity
  private var feedbackAt = -Double.infinity
  private var positioning = false
  private var transit: DoorTransit?
  private var crossed = [Passage]()
  private var deferred = DeferredDoors()
  public private(set) var doorwayHoverSeconds = 0.0
  public var airHoverSeconds: Double { air.seconds + doorwayHoverSeconds }
  private var levelUntil = 0.0
  private var padPass = PadPass()
  private var returnLooks = ReturnLooks()
  public private(set) var padTimeouts = 0
  public private(set) var awaitingGuardLanding = false
  private var inspectingPad = false
  private var regroup = false
  private var slowLeg = false
  private var reacquireUntil = 0.0
  private var started: Double?
  private var lastTime = -Double.infinity
  private var lastTelemetry = -Double.infinity
  private var lastPose: PoseEstimate?
  private var rejectedAt: Double?
  private var budget: Double?
  private var sinceProgress = 0.0, closest = Double.infinity
  /// The whole-room planner prices its way home itself and has no proposal for the guard.
  public var homeRoute: ExplorerHomeRoute? { nil }
  /// Confirmed additions whose outward transit was refused this sortie.
  /// Feed back to the guide. Never infer refusal from a temporary hover.
  public private(set) var refusedOpenings = Set<String>()
  public private(set) var returnSeconds = 0.0

  private let trackerAware: Bool
  private var guidance = VisualGuidance()
  private var interval = 0.1
  private var camera = PassCamera()
  private var recovery = Recovery()
  private var drift = DriftControl()
  private var response = GuardResponse()
  private var sentMove = false
  private var dwelling = 0.0
  private var dwellPicture: Double?
  private var steeringGoal: Point?

  /// `tour` scans a room as a whole instead of view by view. Only a simulated drone gets it.
  /// `still` shortens the wait at a door, for made-up homes that have no draught at all.
  public init(trackerAware: Bool = true, tour: Bool = false, still: Bool = false) {
    self.trackerAware = trackerAware
    self.still = still
    tourMode = tour ? "4" : ProcessInfo.processInfo.environment["DRONE_ROOM_TOUR"]
  }
  private let tourMode: String?
  private let still: Bool
  /// The mission grew while the first room was being scanned.
  private var nextRoom = false
  /// The middle of the next room and the proved way back from there, once it is on its way.
  private var hop: (centre: Point, back: [Point], room: RoomFlight)?
  private var hopUntil = -Double.infinity
  private var hopClosed: Double?
  private var idle = Standstill()
  /// Set while the tour runs in a room behind a door.
  private var base: (centre: Point, back: [Point])?

  public func configure(mission: Mission, aircraftCeiling: Double, legalCeiling: Double)
    async throws
  {
    var next = try MissionPlan(mission, aircraft: aircraftCeiling, legal: legalCeiling)
    if let plan, survey != nil && !landing {
      guard next.ceiling <= plan.ceiling, mission.mayFly.starts(with: plan.mission.mayFly),
        mission.avoid == plan.mission.avoid, mission.launches == plan.mission.launches
      else { throw DroneFailure.refused("Flight limits changed") }
      // The guide can remove finished targets from scan. Keep the
      // original parcel until touchdown even if it was a scan-only area.
      next.parcel = plan.parcel
    }
    // A new depth map or permission expansion does not invalidate a view.
    // Changes to the survey itself or a lower ceiling require a new plan.
    let keep =
      trackerAware && plan?.mission.scan == mission.scan
      && plan?.mission.detail == mission.detail && plan?.ceiling == next.ceiling
      && plan?.mission.heightLimit == mission.heightLimit
      && plan?.mission.order == mission.order
    // A person said yes to the next room. That doesn't change the plan for this one.
    let grows =
      plan.map {
        mission.scan.count > $0.mission.scan.count && mission.scan.starts(with: $0.mission.scan)
          && $0.mission.detail == mission.detail && $0.ceiling == next.ceiling
          && $0.mission.heightLimit == mission.heightLimit
      } == true
    if var active = pass, !active.returning, !keep {
      active.replace(
        with: mission, ceiling: min(next.ceiling, survey?.volume.space.ceiling ?? next.ceiling))
      pass = active
    }
    plan = next
    survey?.volume.mission = mission
    survey?.volume.open(mission)
    survey?.volume.parcel = next.parcel
    survey?.volume.limit = next.ceiling
    survey?.recount()
    if keep { return }
    if room != nil, grows, !returning {
      nextRoom = true
      return
    }
    if room != nil {
      mandatoryReturn = true
      room?.revised?.interrupt(.changed, now: lastTime)
      headHome("room changed")
    }
    target = nil
    path = []
    pitches = []
  }

  public func returnBudget() async -> ReturnBudget { currentReturnBudget }

  /// Allows an isolated control tick to read the budget alongside its map
  /// without opening a suspension point between the two.
  public var currentReturnBudget: ReturnBudget {
    guard survey != nil, !routeHome.isEmpty else { return .noKnownWayHome }
    return .seconds(returnSeconds + passageReserve)
  }

  public func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) throws {
    room = nil
    nextRoom = false
    hop = nil
    base = nil
    idle = Standstill()
    survey = nil
    guard space.valid, scan.launch.sane, space.allows(scan.launch.position.flat, margin: 0.25),
      scan.launch.position.y >= space.floor, scan.launch.position.y + 1.5 < space.ceiling,
      plan?.accepts(scan.launch.position) != false, profile.halfExtents.sane,
      profile.halfExtents.min() > 0, profile.halfExtents.max() <= 1,
      profile.flightSeconds.isFinite, profile.flightSeconds > 0,
      profile.gimbalRange.lowerBound.isFinite, profile.gimbalRange.upperBound.isFinite,
      scan.keyframes.count <= 512
    else { throw DroneFailure.refused("Scan limits") }
    var fresh = Survey(volume: Volume(space: space, launch: scan.launch.position))
    fresh.volume.mission = plan?.mission
    fresh.volume.open(plan?.mission)
    fresh.volume.parcel = plan?.parcel
    fresh.volume.limit = plan?.ceiling ?? space.ceiling
    fresh.volume.speedCap = profile.speedCap
    pass = nil
    if let plan, plan.mission.usesStrips {
      fresh.volume.atlas = SurveyGrid(space)
      pass = WidePass(
        mission: plan.mission,
        home: scan.launch.position + Point(0, 1.2, 0),
        ceiling: min(space.ceiling, plan.ceiling))
    }
    for f in scan.keyframes {
      fresh.observe(f.depth, spin: true)
      fresh.landmarks.observe(f.depth, picture: f.picture)
    }
    try fresh.volume.mesh(scan)
    visited = []
    if let resume {
      guard resume.count <= 24_000_000 else { throw DroneFailure.refused("Resume size") }
      let data = try JSONDecoder().decode(Checkpoint.self, from: resume)
      guard data.version == 1, data.space == space,
        data.launch == scan.launch
          || (plan?.accepts(data.launch.position) == true
            && plan?.mission.launches.isEmpty == false),
        data.detail?.valid != false, data.visited.count <= 1024,
        data.visited.allSatisfy({ $0.sane }),
        data.sightings.keys.allSatisfy({ $0.centre.sane }),
        data.sightings.values.allSatisfy({ abs($0.direction.length - 1) < 1e-5 })
      else { throw DroneFailure.refused("Resume mismatch") }
      // Never restore old clearance. Rebuild from this battery's observations.
      pass?.observed = data.detail ?? Detail()
      fresh.sightings = data.sightings
      fresh.recount()
      visited = data.visited
    }
    if trackerAware, profile.simulated, pass == nil,
      let mode = tourMode,
      mode == "1" || mode == "2" || mode == "3" || mode == "4", let plan,
      let planner = RoomTour(mission: plan.mission, profile: profile, launch: scan.launch.position, roof: true),
      !planner.wide
    {
      var sketch = RoomSketch()
      for frame in scan.keyframes { sketch.observe(frame.depth) }
      room = RoomFlight(planner: planner, sketch: sketch, map: fresh.volume)
      if mode != "1" {
        room?.revised = RoomPass(home: planner.home, surfaceDetail: mode == "3" || mode == "4",
                                 finishing: mode == "4")
      }
    }
    survey = fresh
    self.profile = profile
    launch = scan.launch
    home = scan.launch.position + Point(0, 1.2, 0)
    lastTime = -.infinity
    lastTelemetry = -.infinity
    lastPose = nil
    guidance = VisualGuidance()
    camera = PassCamera()
    recovery = Recovery()
    drift = DriftControl()
    response = GuardResponse()
    sentMove = false
    dwelling = 0
    dwellPicture = nil
    steeringGoal = nil
    interval = 0.1
    rejectedAt = nil
    budget = nil
    returnSeconds = FlightBudget.touchdown
    routeHome = [home]
    exhaustion = .infinity
    lastOrder = nil
    returning = false
    landing = false
    mandatoryReturn = false
    pendingLanding = false
    padWaitReason = nil
    nextProbe = -.infinity
    returnReason = nil
    deferredStations = []
    attemptedLeg = false
    blockedLeg = nil
    turnOnly = false
    endSearch()
    routeIssue = nil
    rescanUntil = 0
    transit = nil
    deferred = DeferredDoors()
    crossed = []
    refusedOpenings.removeAll()
    doorwayHoverSeconds = 0
    air = AirSurvey()
    measuredAt = -.infinity
    feedbackAt = -.infinity
    positioning = false
    levelUntil = 0
    padPass = PadPass()
    returnLooks = ReturnLooks()
    padTimeouts = 0
    awaitingGuardLanding = false
    inspectingPad = false
    slowLeg = false
    regroup = false
    reacquireUntil = 0
    started = nil
    path = []
    target = nil
    pitches = []
    previousYaw = nil
    sweep = 0
    aligned = false
    closest = .infinity
  }

  public func saved() throws -> Data {
    guard let launch, let survey else { throw DroneFailure.refused("No scan") }
    let data = try JSONEncoder().encode(
      Checkpoint(
        version: 1, launch: launch, space: survey.volume.space,
        sightings: survey.sightings, visited: visited, detail: pass?.observed))
    guard data.count <= 24_000_000, visited.count <= 1024
    else { throw DroneFailure.refused("Resume size") }
    return data
  }

  public func simulatePageLoss(at p: SIMD3<Double>) {
    guard profile?.simulated == true, p.sane else { return }
    survey?.volume.atlas?.failed = true
    survey?.volume.evidence.close(Key(p).tile)
  }

  public func freeSpace() -> any FreeSpace {
    guard let survey else { return Closed() }
    return survey.volume
  }

  public func missionMap() -> ExplorationMap {
    guard let profile, let survey else { return ExplorationMap(cells: []) }
    if let grid = survey.volume.atlas, let pass {
      return grid.topView(volume: survey.volume, profile: profile, detail: pass.observed)
    }
    return survey.topView(profile: profile, home: home)
  }

  public var speedRule: String { pass?.speedRule ?? "local planner" }

  public func progress() -> ScanProgress {
    let coverage: Double
    if let pass, let plan {
      coverage = pass.observed.coverage(in: plan.mission)
    } else {
      coverage = survey?.coverage ?? 0
    }
    return .init(coverage: coverage, secondsLeft: budget, path: path)
  }

  public func observe(_ depth: DepthView) {
    if lastTime.isFinite {
      guard depth.time >= lastTime - 0.55, depth.time <= lastTime + 0.5 else { return }
    }
    if lastPose?.source == .gps { return }
    if let previous = lastPose, let camera = previous.camera ?? previous.body {
      let age = abs(depth.time - previous.time)
      guard age < 0.75,
        (depth.camera.position - camera.position).length <= 0.25 + (profile?.speedCap ?? 1) * age,
        rejectedAt == nil
      else { return }
    }
    let before = survey?.last
    survey?.observe(depth)
    if survey?.last != before { room?.observe(depth) }
    if pass != nil, let survey, survey.last != before {
      pass?.observed.observe(depth, map: survey.volume)
    }
  }

  /// Use the same stationary footprint and observation deadline as the
  /// independent guard. A smaller planning box cannot authorize descent.
  private func inspectPad(
    _ map: Volume, pose: PoseEstimate, body: Pose, profile: DroneProfile,
    telemetry: Telemetry, now: Double
  ) -> FlightWish {
    let p = body.position
    let down = profile.gimbalRange.lowerBound
    let hold = FlightWish(phase: .hover, gimbalPitch: down)
    let age = now - min(pose.time, telemetry.receivedAt)
    var proof = pose
    if let visual = pose.velocity, let fc = telemetry.velocity {
      if (visual - DriftControl.worldVelocity(fc, body: body)).length > 0.03 {
        proof.velocityError = max(proof.velocityError, 0.08)
      }
    } else {
      proof.velocityError = max(proof.velocityError, 0.05)
    }
    let half =
      profile.halfExtents.length + 0.08
      + proof.sweepBound(
        age: age, speed: 0, braking: profile.fullStick?.braking ?? 0, wind: profile.wind + 0.12)
    guard half.isFinite else { return hold }
    let footprint = Point(repeating: half)
    let lateral = (Point(home.x, p.y, home.z) - p).length
    if pose.camera != nil, pose.forApproach(at: now), lateral < 0.10,
      case .clear(_, let seen) = map.landingShaft(at: p, halfExtents: footprint),
      (0...0.5).contains(now - seen)
    {
      padPass.finish()
      return land("fresh pad")
    }
    guard padPass.start(at: now, position: p, home: home, yaw: body.yaw, final: true) else {
      return hold
    }
    if padPass.expired(at: now) {
      padPass.finish()
      drift = DriftControl()
      padTimeouts += 1
      // Never manufacture a clear shaft. While there is time, spend
      // another pass collecting different views, then come back.
      if !mandatoryReturn, (budget ?? 0) > returnSeconds + 70, !routeHome.isEmpty,
        pose.forApproach(at: now), pass?.strips.isEmpty != true
      {
        pass?.resume(at: p, now: now)
        return anotherView(from: body, now: now)
      }
      // LAND is a request to FlightGuard to seek a verified site. Only
      // the guard can order an unverified descent on its existing rules.
      awaitingGuardLanding = true
      return land("pad inspection timeout")
    }
    guard pose.camera != nil, pose.forApproach(at: now) else { return hold }
    return padPass.look(
      from: p, home: home, map: map, box: footprint, now: now,
      measuredPitch: telemetry.gimbalPitch ?? 0)
  }

  private func anotherView(from body: Pose, now: Double) -> FlightWish {
    pendingLanding = false
    padWaitReason = nil
    levelUntil = now + 10
    inspectingPad = false
    returning = false
    regroup = false
    sinceProgress = now
    path = []
    pitches = []
    target = Viewpoint(position: body.position, yaw: body.yaw, pitch: 0, score: 0)
    guidance.arcStart = nil
    sweep = 0
    return .init(phase: .hover)
  }

  private var passageReserve: Double { Double(crossed.count) * DoorTransit.allowance }

  /// A person wants it back. From here on this flight never returns to scanning.
  public func comeHome() {
    guard survey != nil, !landing else { return }
    mandatoryReturn = true
    room?.revised?.interrupt(.order, now: lastTime)
    if pass != nil { pass?.returning = true } else { headHome("person") }
  }

  private func endSearch() {
    searchUntil = 0
    searchPicture = -.infinity
    searchReason = nil
  }

  private func headHome(_ reason: String) {
    if !returning {
      if room != nil { sinceProgress = lastTime }
      print("ROOM_HOME", lastTime, reason)
      returnReason = reason
      endSearch()
      returning = true
      target = nil
      path = []
      pitches = []
      closest = .infinity
    }
  }

  private func land(_ reason: String) -> FlightWish {
    // The pinned recorder exposes padWaitReason throughout the land phase.
    if !landing { padWaitReason = reason }
    pendingLanding = false
    landing = true
    path = []
    return .init(phase: .land)
  }

  /// A short hold keeps the survey goal. An active attempt to look back
  /// or retrace the route has a different photographic objective.
  public var seekingLock: Bool { reacquireUntil > 0 && !returning && pass?.returning != true }

  /// Diagnostic station identity. Path bends and recovery holds are not new goals.
  public var goalPosition: SIMD3<Double>? {
    if returning || pass?.returning == true { return home }
    if let pass {
      guard let end = pass.lanes.first else { return nil }
      return Point(end.x, pass.near ? pass.closeHeight : pass.desiredHeight, end.y)
    }
    return target?.position
  }

  private func deferStation(_ view: Viewpoint, reason: String, now: Double) {
    if hop != nil, now < hopUntil {
      // The line to the next room is proved. Settle and try it again.
      blockedLeg = nil
      return
    }
    deferredStations.append((view.position, path.first, now + 20))
    searchReason = reason
    target = nil
    path = []
    pitches = []
    closest = .infinity
    guidance.arcStart = nil
    blockedLeg = nil
  }

  /// The live API exposes .blocked. The individual brake and direction
  /// diagnoses are offline replay data. Time only consecutive refusals
  /// of this survey segment on fresh pictures, never a held callback.
  private func recordRefusal(_ reason: FlightGuardCore.Reason, at time: Double) {
    guard reason == .blocked, attemptedLeg, let view = target, let picture = lastPose?.time,
      !returning, !mandatoryReturn, !landing, !routeHome.isEmpty
    else {
      blockedLeg = nil
      return
    }
    guard var leg = blockedLeg, leg.goal == view.position, leg.node == path.first,
      time - leg.last <= 0.25, picture > leg.picture, picture - leg.picture <= 0.25
    else {
      blockedLeg = BlockedLeg(
        goal: view.position, node: path.first, since: time, last: time, picture: picture)
      return
    }
    leg.last = time
    leg.picture = picture
    blockedLeg = leg
    if time - leg.since >= 2 {
      drift = DriftControl()
      deferStation(view, reason: "blocked for two seconds", now: time)
    }
  }

  /// Optional feedback from the decision on this tick. The guard owns
  /// the estimate. Its value can only shorten a measurement wait.
  public func observeGuard(_ reason: FlightGuardCore.Reason, at time: Double, windAllowance: Double)
  {
    guard let profile, time.isFinite, time == lastTime, time > feedbackAt else { return }
    feedbackAt = time
    switch reason {
    case .operatorLand, .stopped, .aircraft, .landed, .silent, .takeOffTimeout:
      // These are external orders, never a discretionary planner timeout.
      if !landing {
        room?.revised?.interrupt(reason == .operatorLand ? .order : .latched, now: time)
        padWaitReason = "guard " + String(describing: reason)
      }
      landing = true
    case .battery:
      room?.revised?.interrupt(.reserve, now: time)
      // The guard may still be flying a proved way home.
      mandatoryReturn = true
      if pass != nil { pass?.returning = true } else { headHome("guard battery") }
    default: break
    }
    recordRefusal(reason, at: time)
    response.observe(reason, at: time)
    if reason != .explorer {
      drift.brake()
      if DoorTransit.refused(reason, requestedMove: sentMove) {
        transit?.refuse(at: time)
      }
    }
    measuredAt =
      reason == .explorer && (0..<profile.wind).contains(windAllowance) ? time : -.infinity
  }

  /// On the proved line to the next room and back in a made-up home: there is no draught to listen
  /// for at the door, and the guard still checks every step.
  private var straightOn: Bool { still && profile?.simulated == true && (hop != nil || base != nil) }

  private func doorway(
    _ request: FlightWish, pose: PoseEstimate, telemetry: Telemetry,
    now: Double, profile: DroneProfile, map: Volume
  ) -> FlightWish? {
    guard !straightOn, let p = pose.body?.position, pose.source == .camera, pose.camera != nil,
      !positioning, !padPass.active, !inspectingPad,
      request.phase == .explore || request.phase == .goHome
    else { return nil }
    let goingHome = returning || pass?.returning == true
    if transit == nil {
      guard let next = path.first,
        let opening = Passage.find(
          from: p, along: request.velocity, map: map, structural: true),
        opening.beyond(p) <= 0, opening.beyond(next) > 0
      else { return nil }
      guard opening.isOpen(in: map, plan?.mission, goingHome: goingHome), !deferred.blocks(from: p, to: next, at: now),
        goingHome || (budget ?? 0) > returnSeconds + 2 * DoorTransit.allowance + 50
      else {
        return skip(opening, at: now, goingHome: goingHome)
      }
      transit = DoorTransit(
        opening, at: now, patience: still && profile.simulated ? 3 : AirSurvey.duration)
      guidance.passage = nil
      drift = DriftControl()
    }
    guard var crossing = transit else { return nil }
    sinceProgress = now
    let held = crossing.seconds
    var result = crossing.request(
      map: map, pose: pose, telemetry: telemetry,
      profile: profile, now: now, measured: (0...0.15).contains(now - measuredAt))
    doorwayHoverSeconds += crossing.seconds - held
    transit = crossing
    if crossing.stage == .refused {
      return skip(crossing.door, at: now, goingHome: goingHome)
    }
    if crossing.stage == .complete {
      transit = nil
      let near = crossing.near
      if let last = crossed.last, (last.centre - crossing.door.centre).length < 0.6,
        (last.forward * crossing.door.forward).sum() < -0.9
      {
        crossed.removeLast()
      } else {
        crossed.append(crossing.door)
      }
      if !goingHome && pass == nil {
        routeHome.insert(near, at: 0)
      }
      closest = .infinity
    }
    if goingHome && result.phase == .explore { result.phase = .goHome }
    return result
  }

  private func skip(_ opening: Passage, at now: Double, goingHome: Bool) -> FlightWish {
    if !goingHome, let area = opening.addition(in: plan?.mission) {
      refusedOpenings.insert(area.id)
    }
    let stranded =
      transit?.straight == true
      || (lastPose?.body.map { opening.beyond($0.position) > -0.2 } ?? false)
    transit = nil
    guidance.passage = nil
    drift = DriftControl()
    deferred.add(opening, at: now)
    if goingHome || stranded {
      awaitingGuardLanding = true
      return land("doorway diversion")
    }
    if var wide = pass {
      if !wide.lanes.isEmpty { wide.lanes.removeFirst() }
      self.pass = wide
    }
    path = []
    target = nil
    pitches = []
    sinceProgress = now
    closest = .infinity
    return .init(phase: .hover)
  }

  public func wish(pose: PoseEstimate, telemetry t: Telemetry, now: Double) -> FlightWish {
    if room != nil && !returning { searchReason = "awaiting fix" }
    positioning = false
    sentMove = false
    attemptedLeg = false
    let previous = lastPose?.time
    // Charge even ticks rejected before navigate can consume a pose.
    if t.flight == .flying, now.isFinite, now >= lastTime, !landing, !returning,
      let profile, let left = room?.revised?.clock.update(
        at: now, endurance: profile.flightSeconds, percent: t.batteryPercent)
    {
      budget = max(0, left - passageReserve)
      if left - passageReserve <= returnSeconds + 50 {
        room?.revised?.interrupt(.reserve, now: now)
        mandatoryReturn = true
        headHome("reserve")
      }
    }
    var wish = navigate(pose: pose, telemetry: t, now: now)
    if t.flight == .flying, !landing, !returning, let tick = room?.revised?.tick,
      tick != now, now.isFinite {
      let cause: RoomInterruptions.Cause = !pose.usableLock ? .fix :
        pose.confidence < 0.75 ? .confidence : !pose.forApproach(at: now) ? .limits : .fix
      room?.revised?.interrupt(cause, now: now)
      searchReason = cause.rawValue
      if room?.revised?.episodes.record(cause, at:now) == .returning,
        !routeHome.isEmpty {
        // An unusable fix cannot start even a local retrace.
        mandatoryReturn = true
        headHome("untrusted retrace")
        return .init(phase:.hover)
      }
    }
    // Also while it only holds: after a pause or a gap in the pictures the long interval would
    // otherwise forbid every turn, and nothing would ever shorten it again.
    if let previous, pose.time > previous { interval = pose.time - previous }
    guard trackerAware, let survey, let profile, let body = pose.body, lastPose == pose,
      !landing, wish.phase != .done, wish.phase != .hover || wish.gimbalPitch != nil
    else { return wish }
    if transit != nil
      && (pose.camera == nil || !pose.forApproach(at: now))
    {
      return .init(phase: .hover)
    }
    if steeringGoal != goalPosition {
      steeringGoal = goalPosition
      turnOnly = false
      guidance.bearing = BearingCommitment()
    }
    let crossing = doorway(
      wish, pose: pose, telemetry: t, now: now, profile: profile, map: survey.volume)
    if let crossing {
      wish = crossing
      if wish.phase == .land || wish.phase == .hover { return wish }
    }
    let touring = (room != nil && !returning) || straightOn
    let stage: (pass: CameraPass, pitch: Double)?
    if room != nil, !returning, let room, let pitch = wish.gimbalPitch {
      stage = (.room(room.serial), pitch)
    } else {
      stage = cameraPass(at: body.position, wish: wish, profile: profile)
    }
    // Score the same pitch we intend to fly. Neither a map refresh nor a
    // recovery request can substitute another pitch mid-pass.
    if let stage { wish.gimbalPitch = stage.pitch }
    if !touring && crossing == nil && !positioning && !padPass.active && !inspectingPad
      && pass?.samplingLaunch != true
      && pose.forRecovery(at: now)
      && (pass?.returning != true || wish.phase == .goHome)
    {
      let bound = pose.sweepBound(
        age: now - min(pose.time, t.receivedAt), speed: 0.16,
        braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
      wish = guidance.guide(
        wish, survey: survey, body: body, pose: pose, lens: profile.lens,
        box: Point(repeating: profile.halfExtents.length + 0.08 + bound), interval: interval,
        now: now,
        canDetour: !returning && pass?.returning != true && (budget ?? 0) > returnSeconds + 32
          && ((searchUntil == 0 && !turnOnly) || !pose.forApproach(at: now)),
        crossingSpeed: DriftControl.cruise, profile: pass == nil ? nil : profile)
    }
    if pose.source == .camera, pose.camera != nil || !pose.forRecovery(at: now) {
      let requested = wish
      attemptedLeg = pass == nil && !returning && !positioning && transit == nil
        && !padPass.active && !inspectingPad && crossed.isEmpty && pose.forApproach(at: now)
        && (requested.phase == .explore || requested.phase == .turn)
        && (requested.velocity.length > 0 || requested.turn != 0)
      let controller = t.velocity.map { DriftControl.worldVelocity($0, body: body) }
      func prove(_ direction: Point, _ request: Double) -> Double {
        if !pose.forRecovery(at: now) && direction.y != 0 { return 0 }
        return DriftControl.speed(
          direction: direction, request: request, pose: pose, telemetry: t,
          profile: profile, map: survey.volume, now: now)
      }
      wish = drift.shape(
        requested, position: body.position, visual: pose.velocity, controller: controller,
        picture: pose.time, telemetry: t.receivedAt, now: now, prove: prove)
      if !touring, wish.phase == .hover, transit == nil, !padPass.active, !positioning,
        profile.simulated, pose.forApproach(at: now),
        let alternative = response.transition(
          requested, waited: drift.waited(at: now),
          visual: pose.velocity, controller: controller, sigma: pose.velocityError, now: now,
          prove: prove)
      {
        wish = alternative
      }
      if let transit { wish = transit.constrain(wish) }
      if drift.expired && touring && !returning && room != nil {
        room?.skip("settle timeout", now: now)
      } else if drift.expired && transit != nil {
        transit?.refuse(at: now)
      } else if drift.expired && positioning {
        air.stop()
      } else if drift.expired && padPass.active {
        if !padPass.final {
          padPass.finish()
          levelUntil = now + 10
        }
      } else if drift.expired, pass == nil, !returning, !mandatoryReturn, crossed.isEmpty,
        !routeHome.isEmpty, (budget ?? 0) > returnSeconds + 70,
        pose.forApproach(at: now), let view = target
      {
        // A failed start blocks this translation. A sideways baseline
        // during a turn is optional, so finish the bearing without it.
        if path.isEmpty {
          turnOnly = true
        } else {
          deferStation(view, reason: "settle timeout", now: now)
        }
      } else if drift.expired {
        // Preserve mandatory returns and their stall clocks.
        if pass != nil { pass?.returning = true } else { headHome("settle timeout") }
        regroup = false
        // Retain progress on a return leg. Re-inserting the first
        // waypoint on every failed start would reset the stall clock.
      }
    } else {
      drift = DriftControl()
    }
    sentMove = wish.velocity.length > 0
    wish.gimbalPitch = nil
    guard transit?.straight != true, pose.forApproach(at: now),
      pose.source == .camera,
      let optical = pose.camera, optical.sane, let stage
    else { return wish }
    let measured = t.gimbalPitch ?? asin(max(-1, min(1, optical.rotate(Point(0, 0, -1)).y)))
    wish.gimbalPitch = camera.slew(
      stage.pass, pitch: stage.pitch, measured: measured, picture: pose.time, now: now,
      profile: profile)
    return wish
  }

  private func cameraPass(at point: Point, wish: FlightWish, profile: DroneProfile)
    -> (pass: CameraPass, pitch: Double)?
  {
    if levelUntil > 0 || searchUntil > 0 { return (.level, 0) }
    guard let goal = goalPosition else { return nil }
    if padPass.active && !padPass.final { return (.sampling, padPass.pitch) }
    if inspectingPad
      || (pass?.returning == true
        && (camera.pass == .pad
          || (wish.phase == .hover && (point - (pass?.home ?? home)).length < 0.12)))
    {
      return (.pad, profile.gimbalRange.lowerBound)
    }
    if returning || pass?.returning == true { return (.home, -0.12) }
    if let pass {
      return (.strip(goal), pass.lanes.count > 1 ? -0.08 : (pass.near ? -1.30 : -0.82))
    }
    return PassCamera.view(
      goal: goal, travelling: !path.isEmpty,
      pitch: visited.isEmpty ? 0 : (target?.pitch ?? 0))
  }

  private struct StationPlan {
    let view: Viewpoint
    let path: [Point]
    let back: [Point]
    let slow: Bool
  }

  /// The most open place behind the door that was asked about, and the way there and back.
  private func nextStart(from p: Point, map: Volume, box: Point, yaw: Double)
    -> (hop: (centre: Point, back: [Point], room: RoomFlight), path: [Point])?
  {
    guard let room, let mission = plan?.mission else { return nil }
    let first = room.planner
    let rooms = Array(mission.scan.dropFirst())
    let routes = Routes(map: map, box: box, from: p, home: home)
    let corners = [Point(0.8, 0, 0.8), Point(-0.8, 0, 0.8), Point(0.8, 0, -0.8), Point(-0.8, 0, -0.8)]
    var best: (score: Double, centre: Point, path: [Point])?
    for node in routes.nodes {
      let q = routes.point(node)
      guard abs(q.y - home.y) < 0.17, !first.mission.scan.contains(where: { $0.includes(q) }),
        rooms.contains(where: { $0.includes(q) })
      else { continue }
      let open = corners.reduce(0.0) { sum, d in
        sum + (map.clear(q, q + d, box) ? 1 : map.clear(q, q + d * 0.5, box) ? 0.4 : 0)
      }
      let score = open + (map.fits(q, box + 0.2) ? 0.5 : 0)
      guard score > (best?.score ?? 0.9) else { continue }
      let way = routes.path(to: q)
      if !way.isEmpty { best = (score, q, way) }
    }
    if let found = best, let way = centred(found.path, from: p, map: map, box: box) {
      best?.path = way
    }
    guard let best else { return nil }
    print("ROOM_NEXT", p, best.path, mission.mayFly.map { ($0.floor as Any, $0.ceiling as Any, $0.error) }, box)
    let planner = RoomTour(first, next: rooms, centre: best.centre)
    var flight = RoomFlight(planner: planner, sketch: room.sketch, map: map)
    flight.revised = RoomPass(home: best.centre)
    flight.revised?.goesOn = true
    let out = Array(best.path.dropLast().reversed())
    let direct = out.last.map { map.clear($0, home, box) } ?? true
    let back = out + (direct ? [home] : [p, home])
    return ((best.centre, back, flight), best.path)
  }

  /// Through the middle of the door, not along the lattice. The leg that leaves the first room is
  /// moved sideways to where it has the most air on both sides, and starts where the drone is well
  /// inside both areas it may fly in, so that it never hangs between the two.
  private func centred(_ path: [Point], from p: Point, map: Volume, box: Point) -> [Point]? {
    guard let mission = plan?.mission, let first = room?.planner.mission.scan.first,
      let i = path.indices.first(where: {
        first.includes($0 == 0 ? p : path[$0 - 1]) && !first.includes(path[$0])
      })
    else { return nil }
    let a = i == 0 ? p : path[i - 1]
    let b = path[i]
    let along = abs(b.x - a.x) > abs(b.z - a.z) ? 0 : 2
    var ahead = Point.zero
    ahead[along] = b[along] > a[along] ? 1 : -1
    let side = along == 0 ? Point(0, 0, 1) : Point(1, 0, 0)
    // Both ways of counting the same air: in the map, and in what the person allowed.
    let areas = mission.mayFly.map {
      Mission(scan: [$0], mayFly: [$0], heightLimit: mission.heightLimit)
    }
    func inside(_ q: Point) -> Double {
      let air = areas.compactMap { area in
        (0...12).last { area.allows(q, halfExtents: box + Point(0.04, 0, 0.04) * Double($0)) }
      }.sorted()
      guard air.count > 1, let most = air.last else { return -2 }
      return 0.04 * Double(air[air.count - 2]) + 0.001 * Double(most)
    }
    var best: (score: Double, way: [Point])?
    for step in 0...16 {
      let shift = Double((step + 1) / 2) * (step % 2 == 0 ? 0.08 : -0.08)
      let r = b + side * shift
      guard i + 1 == path.count || map.clear(r, path[i + 1], box),
        let margin = [0.0, 0.08, 0.16, 0.24, 0.32, 0.4, 0.48].last(where: {
          map.clear(a + side * shift, r, box + side * $0)
        })
      else { continue }
      for back in 0...14 {
        let q = a + side * shift - ahead * (0.08 * Double(back))
        // The guard keeps farther from both than the map asks for, so the smaller of the two counts.
        let both = inside(q)
        let score = min(margin, both) + 0.1 * (margin + both)
        guard score > (best?.score ?? -4) + 1e-9, map.clear(p, q, box), map.clear(q, r, box) else {
          continue
        }
        best = (score, [q, r] + Array(path[(i + 1)...]))
      }
    }
    return best?.way
  }

  /// A failed search must leave the active return leg intact.
  private func stationPlan(
    from p: Point, pose: PoseEstimate, telemetry t: Telemetry, now: Double,
    survey: Survey, profile: DroneProfile, remaining: Double
  ) -> StationPlan? {
    deferredStations.removeAll { now >= $0.until }
    let excluded = deferredStations.map(\.position)
    let failedNodes = deferredStations.compactMap(\.node)
    let map = survey.volume
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let age = now - min(pose.time, t.receivedAt)
    let sweep = BrakeSweep(
      pose: pose, telemetry: t, profile: profile, launch: map.launch, now: now)
    if trackerAware && pose.camera != nil && sweep == nil { return nil }
    // Try a settling approach on fresh telemetry if cruise does not fit.
    for slow in [false, true] {
      let settled = pose.sweepBound(
        age: slow ? age : max(0.16, age), speed: slow ? 0.05 : 0.1,
        braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
      guard settled.isFinite else { return nil }
      var station = Point(radius, profile.halfExtents.y, radius) + 0.08 + settled
      if let sweep {
        let stopping = sweep.stationBox(speed: slow ? 0.05 : 0.1)
        guard stopping.sane else { return nil }
        for axis in 0..<3 { station[axis] = max(station[axis], stopping[axis]) }
      }
      let routes = Routes(map: map, box: station, from: p, home: home)
      guard let next = routes.best(
        survey: survey, visited: visited, returnPath: routeHome,
        seconds: remaining - returnSeconds, infill: slow,
        lens: trackerAware ? profile.lens : nil, currentBound: pose.positionBound(age: age),
        deferred: deferred, now: now, excluding: excluded,
        canStart: { destination in
          // Replacing a refused leg or withdrawing a stalled return must
          // lead to a new station. Flying to the pad is still a return.
          if (pendingLanding || !excluded.isEmpty) && (destination - home).length < 0.105 {
            return false
          }
          guard let sweep else { return true }
          let leg = routes.path(to: destination)
          // A different destination can still share the rejected first bend.
          guard let node = leg.first(where: { ($0 - p).length >= 0.105 }),
            failedNodes.allSatisfy({ ($0 - node).length > 0.105 })
          else { return false }
          let aim = node - p
          return sweep.speed(along: aim / aim.length, request: slow ? 0.05 : 0.1, in: map) > 0
        })
      else { continue }
      let leg = routes.path(to: next.position)
      guard !leg.isEmpty else { continue }
      let back = map.clear(p, home, station) ? [p, home] : [p] + routeHome
      if pendingLanding {
        // A previous return quote alone cannot justify leaving again.
        let retrace = Array(leg.reversed()) + back
        guard zip(retrace, retrace.dropFirst()).allSatisfy({ map.clear($0, $1, station) })
        else { continue }
      }
      return StationPlan(view: next, path: leg, back: back, slow: slow)
    }
    return nil
  }

  private func accept(_ plan: StationPlan) {
    endSearch()
    path = plan.path
    slowLeg = plan.slow
    guidance.arcStart = nil
    target = plan.view
    routeHome = plan.back
  }

  /// FlightGuard can begin descent on the first LAND. Its reason alone
  /// cannot distinguish descent from a request for another pad picture.
  /// Reconsider the proposal here, before handing it to the guard.
  private func reconsiderLanding(
    from p: Point, pose: PoseEstimate, telemetry t: Telemetry, now: Double,
    survey: Survey, profile: DroneProfile, remaining: Double
  ) -> FlightWish? {
    guard pendingLanding else { return nil }
    guard !mandatoryReturn, remaining > returnSeconds + 70 else {
      awaitingGuardLanding = true
      return land("return margin")
    }
    guard pose.forApproach(at: now), pose.camera != nil, pose.velocity != nil,
      t.velocity?.sane == true, now >= nextProbe
    else { return nil }
    nextProbe = now + 1
    padWaitReason = "no affordable station"
    guard let plan = stationPlan(
      from: p, pose: pose, telemetry: t, now: now, survey: survey,
      profile: profile, remaining: remaining),
      plan.view.score > 0, (plan.view.position - p).length >= Routes.spacing,
      FlightBudget.canSurvey(
        remaining: remaining, returnSeconds: returnSeconds,
        detour: FlightBudget.travel(from: p, path: plan.path))
    else { return nil }

    // Commit a real destination, never credit a visit for a timeout.
    // Leave at least 30 s between restarts, even if the tracker
    // refreshes the map after a second failed start.
    nextProbe = now + 30
    pendingLanding = false
    padWaitReason = nil
    returning = false
    regroup = false
    inspectingPad = false
    padPass.finish()
    drift = DriftControl()
    pitches = []
    previousYaw = nil
    sweep = 0
    closest = .infinity
    sinceProgress = now
    accept(plan)
    return .init(phase: .hover)
  }

  private func navigate(pose: PoseEstimate, telemetry t: Telemetry, now: Double) -> FlightWish {
    let hover = FlightWish(phase: .hover)
    if landing {
      // Keep validating descent images even after LAND. The guard may
      // need several seconds of fresh shaft evidence while stationary.
      if now.isFinite, now >= lastTime, pose.forRecovery(at: now),
        (0...0.5).contains(now - pose.time), let body = pose.body, body.sane,
        let previous = lastPose, let old = previous.body, pose.time > previous.time,
        (body.position - old.position).length <= 2 * min(0.5, pose.time - previous.time)
          + previous.error + pose.error + 0.05, rejectedAt == nil
      {
        lastTime = now
        lastPose = pose
      }
      return t.flight == .grounded && t.motorsOn == false && (0...0.5).contains(now - t.receivedAt)
        ? .init(phase: .done) : land("continuing descent")
    }
    guard let profile, survey != nil, now.isFinite, now >= 0, now >= lastTime else { return hover }
    lastTime = now
    guard t.receivedAt >= lastTelemetry, (0...0.5).contains(now - t.receivedAt) else {
      return hover
    }
    if let order = t.sourceOrder, let old = lastOrder, order < old { return hover }
    lastOrder = t.sourceOrder ?? lastOrder
    lastTelemetry = t.receivedAt
    if t.landingDemanded || t.flight == .landing || t.batteryCritical || t.landingReason != nil
      || t.confirmationRequestedAt != nil
    {
      room?.revised?.interrupt(.aircraft, now: now)
      return land("aircraft demand")
    }
    guard t.flight == .flying, t.motorsOn == true else { return hover }
    survey?.volume.ground = false
    guard let survey, let percent = t.batteryPercent, (0...100).contains(percent),
      (0...0.5).contains(now - pose.time), pose.usableLock,
      (0.5...1).contains(pose.confidence),
      pass != nil || pose.forRecovery(at: now),
      let body = pose.body, body.sane,
      pose.velocity?.sane != false,
      !trackerAware || pose.camera?.sane != false
    else {
      if trackerAware {
        recovery.lost(at: now)
        previousYaw = nil
        dwellPicture = nil
      }
      return hover
    }
    let p = body.position
    if let old = lastPose, let b = old.body {
      let dt = pose.time - old.time
      guard dt >= 0 else { return hover }
      // A persistent jump cannot become credible just by waiting. Bound
      // the time horizon and hold until relocalised, then request landing.
      guard dt > 0 || old == pose,
        (b.position - p).length <= max(2, profile.speedCap) * min(0.5, dt) + old.error + pose.error
          + 0.05
      else {
        let first = rejectedAt ?? now
        rejectedAt = first
        if room?.revised != nil && !returning {
          // A jump is never accepted. With no trusted start for a retrace,
          // remain stopped and let the unchanged guard own loss of lock.
          room?.revised?.interrupt(.fix, now: now)
          if now - first >= 9 {
            mandatoryReturn = true
            headHome("untrusted retrace")
          }
          return hover
        }
        return now - first >= 2 ? land("rejected position") : hover
      }
    }
    rejectedAt = nil
    lastPose = pose
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let position = pose.positionBound(age: now - pose.time)
    let box =
      Point(radius, profile.halfExtents.y, radius)
      + Point(repeating: max(0.13 + 2 * pose.error, 0.08 + position))
    let map = survey.volume
    // Keep tracing through the return. A later noWayHome can be a
    // different cell, even after a valid quote at the last survey wish.
    room?.quote.sample(map: map, p: p, home: base?.centre ?? home, box: box, now: now)
    if started == nil {
      started = now
      sinceProgress = now
      target = .init(position: p, yaw: body.yaw, pitch: 0, score: 0)
    }
    let reserve = max(15, 0.2 * profile.flightSeconds)
    exhaustion = min(exhaustion, now + profile.flightSeconds * percent / 100)
    let remaining = min(exhaustion - now - reserve - passageReserve,
      room?.revised == nil ? .infinity : budget ?? .infinity)
    budget = max(0, remaining)
    if trackerAware, pose.source == .camera, pose.camera != nil, remaining > returnSeconds + 32 {
      let strong =
        pose.forApproach(at: now)
        || (pass != nil && pose.confidence >= 0.75
          && map.allowsTransit(pose, at: now, profile: profile))
      let action = recovery.action(strong: strong, picture: pose.time, now: now)
      // A floor view can lose the horizon. Finish the sample, then
      // recover the known level bearing without turning or translating.
      // Only strong pictures can slew the gimbal in wish().
      if !returning && padPass.active && !padPass.final
        && (padPass.expired(at: now) || action == .retreat)
      {
        padPass.finish()
        drift = DriftControl()
        levelUntil = now + 10
        guidance.arcStart = nil
      }
      if levelUntil > 0 {
        if now < levelUntil && remaining > returnSeconds + 70,
          let pitch = t.gimbalPitch, pitch < -0.06
        {
          sinceProgress = now
          return strong ? .init(phase: .hover, gimbalPitch: 0) : hover
        }
        levelUntil = 0
        reacquireUntil = 0
      }
      if action != .resume && !(inspectingPad && padPass.expired(at: now)) {
        previousYaw = nil
        dwellPicture = nil
        if action == .hold || transit != nil { return hover }
        // Only VisualGuidance may replace this zero-motion request with
        // a checked retreat. A prolonged failure still triggers return.
        if reacquireUntil == 0 { reacquireUntil = now + 1.5 }
        if now < reacquireUntil {
          if returning || pass?.returning == true { return hover }
          return .init(phase: .turn)
        }
      } else {
        reacquireUntil = 0
      }
    }
    if hop != nil, now < hopUntil { sinceProgress = now }
    if let hop, room == nil, !returning, transit == nil, (p - hop.centre).length < 0.15 {
      room = hop.room
      base = (hop.centre, hop.back)
      self.hop = nil
    }
    if room != nil && !returning {
      sinceProgress = now
      target = nil
      path = []
      air.stop()
      let middle = base?.centre ?? home
      if map.clear(p, middle, box) {
        routeHome = base.map { [$0.centre] + $0.back } ?? [home]
        returnSeconds = FlightBudget.travel(from: p, path: routeHome) + FlightBudget.touchdown
      } else {
        routeHome = []
      }
      let goOn =
        nextRoom && crossed.isEmpty && !routeHome.isEmpty
        && remaining > returnSeconds + 2 * DoorTransit.allowance + 100
      room?.revised?.goesOn = goOn || base != nil
      let extra = base.map { FlightBudget.travel(from: $0.centre, path: $0.back) } ?? 0
      let wedged = idle.lasts(at: p, pictures: room?.revised?.taken ?? 0, now: now)
      if wedged { print("ROOM_STUCK", now, p) }
      if !wedged, !(goOn && now - (started ?? now) > 60), let wish = room?.next(survey: survey, pose: pose, telemetry: t, body: body,
        now: now, remaining: remaining - extra, interval: interval, minimum: box) {
        searchReason = room?.reason
        if let aim = room?.aim { path = [aim.position] }
        return wish
      }
      if goOn, let next = nextStart(from: p, map: map, box: box, yaw: body.yaw) {
        // This room has been seen all around and the next one was asked for.
        nextRoom = false
        room = nil
        hop = next.hop
        hopUntil = now + 40
        hopClosed = nil
        target = .init(position: next.hop.centre, yaw: body.yaw, pitch: 0, score: 1)
        path = next.path
        visited.append(p)
        closest = .infinity
      } else {
        mandatoryReturn = true
        headHome(room?.reason ?? "tour")
      }
    }
    if !air.finished && trackerAware {
      if !returning, !padPass.active, remaining > returnSeconds + 70,
        profile.simulated, profile.wind == 0.45, pose.source == .camera,
        pose.camera != nil, pose.velocity != nil, t.velocity != nil,
        pose.forApproach(at: now),
        (p - home).length <= 0.4, map.clear(p, home, box),
        let request = air.request(
          at: p, box: box, map: map, now: now,
          measured: (0...0.15).contains(now - measuredAt))
      {
        positioning = true
        routeHome = [home]
        returnSeconds = FlightBudget.travel(from: p, path: routeHome) + FlightBudget.touchdown
        sinceProgress = now
        return request
      }
      air.stop()
    }
    if transit != nil, pass != nil {
      if remaining <= returnSeconds + 15 { pass?.returning = true }
      return .init(phase: pass?.returning == true ? .goHome : .explore)
    }
    if var pass {
      let result = pass.wish(
        map: map, profile: profile, body: body, pose: pose, remaining: remaining, now: now,
        field: trackerAware ? survey.landmarks : nil)
      path =
        pass.returning
        ? Array(pass.breadcrumb.reversed())
        : pass.lanes.map { Point($0.x, pass.desiredHeight, $0.y) }
      self.pass = pass
      returnSeconds = pass.countdown
      routeHome = Array(pass.breadcrumb.reversed())
      if inspectingPad || pass.atPad(p) {
        inspectingPad = true
        return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
      }
      return result
    }
    routeIssue = nil
    // Follow a checked polyline, including intermediate turns. Revalidate
    // after every map change. A path to the nearer side of a door is not home.
    if returning, routeHome.count > 1, (p - routeHome[0]).length < 0.11,
      map.clear(p, routeHome[1], box)
    {
      routeHome.removeFirst()
    }
    if let first = routeHome.first, map.clear(p, first, box),
      zip(routeHome, routeHome.dropFirst()).allSatisfy({ map.clear($0, $1, box) })
    {
      returnSeconds =
        FlightBudget.travel(from: p, path: routeHome) + FlightBudget.touchdown + abs(
          (routeHome.last ?? home).y - home.y) / 0.18
    } else if let above = map.padApproach(from: p, home: home, box: box) {
      routeHome = [above]
      returnSeconds =
        FlightBudget.travel(from: p, path: routeHome) + FlightBudget.touchdown + abs(p.y - home.y)
        / 0.18
    } else if map.clear(p, home, box) {
      routeHome = [home]
      returnSeconds = FlightBudget.travel(from: p, path: routeHome) + FlightBudget.touchdown
    } else {
      routeHome =
        (p - home).length < 5
        ? Routes(map: map, box: box, from: p, home: home).path(to: home) : []
      if routeHome.isEmpty { routeHome = map.fineReturn(from: p, to: home, box: box) }
      if routeHome.isEmpty {
        routeIssue = map.routeFailure(from: p, home: home, box: box)
        return .init(phase: .hover, gimbalPitch: -1.48)
      }
      returnSeconds = FlightBudget.travel(from: p, path: routeHome) + FlightBudget.touchdown
    }
    if let wish = reconsiderLanding(
      from: p, pose: pose, telemetry: t, now: now, survey: survey,
      profile: profile, remaining: remaining)
    {
      return wish
    }
    // Reserve half the usable confidence interval (0.5...1) for
    // re-localization and the checked return. Never translate on weak lock.
    if inspectingPad && padPass.expired(at: now) {
      return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
    }
    if trackerAware && pose.camera != nil && !pose.forApproach(at: now) {
      // After the short checked retreat, a marginal but still tracked
      // picture is no reason to start translating home immediately. Hold
      // the bearing for up to three more seconds. Recovery still requires
      // the original approach bound and consecutive strong pictures.
      if !returning, !mandatoryReturn, !padPass.active, transit == nil, crossed.isEmpty,
        remaining > returnSeconds + 70, reacquireUntil > 0, now < reacquireUntil + 3,
        pose.forBearing(at: now)
      {
        searchReason = "awaiting approach fix"
        return hover
      }
      headHome("weak fix")
    } else if !pose.forApproach(at: now) {
      if reacquireUntil == 0 { reacquireUntil = now + 1.5 }
      if now < reacquireUntil {
        let familiar = visited.last ?? home
        let bearing = atan2(familiar.x - p.x, p.z - familiar.z)
        return .init(
          phase: .turn, turn: max(-0.6, min(0.6, wrapped(bearing - body.yaw))), gimbalPitch: -0.45)
      }
      headHome("weak fix")
    } else {
      reacquireUntil = 0
      if searchUntil == 0 { searchReason = nil }
    }
    if remaining <= returnSeconds + 15 { headHome("reserve") }
    if transit != nil { return .init(phase: returning ? .goHome : .explore) }
    // At the edge of measured air a new station search can be empty
    // even though the verified way back still works. Replan once from
    // the centre after each successful visit. Never cancel a mandatory
    // return, or spend the reserve on a second look.
    if returning && !mandatoryReturn && regroup && (p - home).length < 0.10 && !inspectingPad {
      regroup = false
      if remaining > returnSeconds + 100 && pose.forApproach(at: now) {
        path = []
        routeHome = [home]
        returning = false
        sinceProgress = now
      }
    }
    if returning,
      (p - home).length < 0.06 || inspectingPad
        || (routeHome.count == 1 && (p - routeHome[0]).length < 0.06)
    {
      inspectingPad = true
      return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
    }
    if trackerAware && !returning && pose.source == .camera && pose.camera != nil
      && pose.velocity != nil && t.velocity != nil && t.gimbalPitch != nil
      && remaining > returnSeconds + 70
    {
      padPass.rearm(away: (p - home).length, station: visited.count)
      if padPass.start(at: now, position: p, home: home, yaw: body.yaw, final: false) {
        sinceProgress = now
        if !padPass.expired(at: now) {
          return padPass.look(
            from: p, home: home, map: map, box: box, now: now, measuredPitch: t.gimbalPitch ?? 0)
        }
        padPass.finish()
        guidance.arcStart = nil
      }
    } else if padPass.active && !padPass.final {
      padPass.finish()
    }
    if !returning && !path.isEmpty && now - sinceProgress > 6,
      visited.allSatisfy({ ($0 - p).length > 0.5 }), remaining > returnSeconds + 65
    {
      // The last part of an approach can close after fresh observations.
      // Take the available angle, then replan from the measured station.
      target = .init(position: p, yaw: body.yaw, pitch: 0, score: 1)
      path = []
      sinceProgress = now
      aligned = true
      pitches = []
      sweep = 0
    }
    if now - sinceProgress > 10 && !pendingLanding {
      if returning {
        // No four-centimetre progress in ten seconds. At the pad,
        // acquire new stereo. Elsewhere ask for guarded diversion.
        if (Point(home.x, p.y, home.z) - p).length < 0.10 {
          inspectingPad = true
          return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
        }
        if trackerAware, !mandatoryReturn, now >= nextProbe, crossed.isEmpty, !inspectingPad,
          returnLooks.take(
            pose: pose, now: now, home: home, map: map, box: box, spare: remaining - returnSeconds)
        {
          drift = DriftControl()
          routeHome = [home]
          return anotherView(from: body, now: now)
        }
        if trackerAware, !mandatoryReturn, crossed.isEmpty, !inspectingPad,
          remaining > returnSeconds + 70
        {
          // Keep following the verified return route between probes.
          pendingLanding = true
          padWaitReason = "stalled return"
        } else {
          awaitingGuardLanding = true
          return land("stalled return")
        }
      } else {
        headHome("no progress")
        sinceProgress = now
      }
    }

    if !returning, hopClosed == nil, let view = target, path.isEmpty {
      if pitches.isEmpty {
        dwelling = 0
        dwellPicture = nil
        let limits = profile.gimbalRange
        // F's linked flight never left the pad during four in-place
        // sweeps. Get a transverse baseline before asking for a steep
        // tilt. Subsequent views start with the highest-scoring bearing.
        let moving = trackerAware && pose.camera != nil
        let choices =
          moving
          ? (visited.isEmpty ? [0.0] : [min(0.35, max(-0.48, view.pitch))])
          : [0.0, -0.78, -1.38, 0.91]
        pitches = choices.sorted { abs($0 - view.pitch) < abs($1 - view.pitch) }
          .map { max(limits.lowerBound, min(limits.upperBound, $0)) }
        previousYaw = nil
        aligned = view.score == 0
      }
      if !aligned {
        let delta = wrapped(view.yaw - body.yaw)
        if abs(delta) > 0.2 {
          return .init(phase: .turn, turn: max(-0.8, min(0.8, delta * 2)), gimbalPitch: pitches[0])
        }
        aligned = true
      }
      if let dwellPicture {
        dwelling += min(0.2, max(0, pose.time - dwellPicture))
      }
      dwellPicture = pose.time
      if let previousYaw {
        let delta = wrapped(body.yaw - previousYaw)
        if abs(delta) < 0.6 {
          sweep += delta
          if delta > 0.005 || (trackerAware && delta > 0.002) { sinceProgress = now }
        }
      }
      previousYaw = body.yaw
      let arc = trackerAware && pose.camera != nil ? Double.pi / 2 : 2 * Double.pi
      if sweep >= arc
        && (!trackerAware || pose.camera == nil || dwelling >= BearingCommitment.dwell)
      {
        pitches.removeFirst()
        sweep = 0
      }
      if let tilt = pitches.first {
        return .init(phase: visited.isEmpty ? .turn : .explore, turn: 0.81, gimbalPitch: tilt)
      }
      visited.append(p)
      target = nil
      // The fraction of discovered voxels is optimistic at blind corners.
      // Leave time for measured infill even after reaching the nominal goal.
      if visited.count >= 5 && survey.coverage >= 0.94
        && remaining <= returnSeconds + 100
      {
        headHome("coverage")
      }
    }

    if now < rescanUntil {
      let tilt = (p - home).length < 0.20 || !map.fits(p, box) ? -1.45 : -0.12
      return .init(phase: .turn, turn: 0.9, gimbalPitch: tilt)
    }
    // A blocked intermediate bend is not a blocked station. Try another
    // proven route to the same view before ranking fresh candidates.
    if trackerAware, !returning, let target, let node = path.first,
      !map.clear(p, node, box)
    {
      let alternate =
        map.clear(p, target.position, box)
        ? [target.position] : map.fineReturn(from: p, to: target.position, box: box)
      if !alternate.isEmpty,
        FlightBudget.canSurvey(
          remaining: remaining, returnSeconds: returnSeconds,
          detour: FlightBudget.travel(from: p, path: alternate))
      {
        path = alternate
        closest = .infinity
      }
    }
    if path.isEmpty || !map.clear(p, path[0], box) {
      if remaining < returnSeconds + 50 { headHome("survey budget") }
      if !returning {
        path = []
        // A single older speed reading can leave even the slow search
        // without a first node. Look for more evidence at the horizon.
        // A search turn earns neither a visit nor exploration time.
        let canLook = trackerAware && pose.camera != nil && pose.forApproach(at: now)
          && crossed.isEmpty && remaining > returnSeconds + 70
        let look = FlightWish(phase: .turn, turn: 0.18, gimbalPitch: 0)
        if searchUntil > now && canLook && pose.time - searchPicture < 0.4 {
          return look
        }
        if let hop {
          // One picture can close the way for a moment. Look ahead, and find another way there.
          let since = hopClosed ?? now
          if hopClosed == nil {
            let cell = RoomFlight.missing(p, path.first ?? hop.centre, box: box, map: map)
            print("ROOM_DOOR", now, p, path.first ?? hop.centre, box, map.fits(p, box),
              cell.map { ($0, map.state(Key($0))) } as Any)
          }
          hopClosed = since
          if now - since < 10, now < hopUntil {
            path =
              map.clear(p, hop.centre, box)
              ? [hop.centre] : map.fineReturn(from: p, to: hop.centre, box: box)
            if path.isEmpty {
              path = Routes(map: map, box: box, from: p, home: home).path(to: hop.centre)
            }
            if !path.isEmpty { hopClosed = nil }
            closest = .infinity
            return .init(phase: .hover, gimbalPitch: 0)
          }
          // The door or the way to it said no.
          self.hop = nil
          hopClosed = nil
          mandatoryReturn = true
          headHome("next room closed")
          path = routeHome
          return hover
        }
        if let plan = stationPlan(
          from: p, pose: pose, telemetry: t, now: now, survey: survey,
          profile: profile, remaining: remaining)
        {
          accept(plan)
        } else if canLook {
          if searchUntil == 0 { searchUntil = now + 8 }
          if now < searchUntil {
            searchReason = "no reachable station"
            searchPicture = pose.time
            target = nil
            return look
          }
        }
        if path.isEmpty && remaining > returnSeconds + 100 && (p - home).length > 0.5 {
          regroup = true
        }
        if path.isEmpty
          || !FlightBudget.canSurvey(
            remaining: remaining, returnSeconds: returnSeconds,
            detour: FlightBudget.travel(from: p, path: path))
        {
          let missing = searchUntil > 0 ? "station search exhausted" : "no station"
          headHome(path.isEmpty ? missing : "detour budget")
        }
      }
      if returning { path = routeHome }
      closest = .infinity
    }
    guard let node = path.first else { return hover }
    let delta = node - p
    let distance = delta.length
    if distance < closest - 0.04 {
      if pendingLanding && closest.isFinite {
        // The aircraft made real progress back towards the pad. A
        // previous stall no longer warrants landing along this leg.
        pendingLanding = false
        padWaitReason = nil
      }
      closest = distance
      sinceProgress = now
    }
    if distance < (returning && path.count == 1 ? 0.06 : 0.105) {
      path.removeFirst()
      if !returning && !path.isEmpty { routeHome.insert(p, at: 0) }
      closest = .infinity
      if returning && path.isEmpty && !regroup {
        if (p - home).length < 0.06 {
          sinceProgress = now
          return .init(phase: .hover, gimbalPitch: -1.48)
        }
        rescanUntil = now + 0.5
        return .init(phase: .turn, turn: 0.9, gimbalPitch: -1.2)
      }
      return hover
    }
    // Hold yaw for the final approach. Small cross-track errors otherwise
    // make the estimated bearing oscillate and repeatedly trigger braking.
    let heading = hypot(delta.x, delta.z) < 0.6 ? body.yaw : atan2(delta.x, -delta.z)
    let speed = map.speedLimit(at: p, along: delta / distance)
    let approach = !returning && slowLeg ? min(speed, max(0.05, (distance - 0.10) * 0.6)) : speed
    let velocity = delta * min(approach * pose.confidence / distance, 1.45)
    return .init(
      phase: returning ? .goHome : .explore, velocity: velocity,
      turn: max(-0.8, min(0.8, wrapped(heading - body.yaw) * 1.5)), gimbalPitch: -0.12)
  }
}
