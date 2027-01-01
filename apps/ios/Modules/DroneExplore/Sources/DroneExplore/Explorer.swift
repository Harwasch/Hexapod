import DroneKit
import Foundation

private struct Checkpoint: Codable {
  let version: Int
  let launch: Pose
  let space: ScanSpace
  let sightings: [Key: Sight]
  let visited: [Point]
  let detail: Detail?
  let exclusions: [ScanExclusion]?
}

private struct Closed: FreeSpace {
  func freeTravel(from: Point, along: Point, halfExtents: Point, limit: Double) -> Double { 0 }
}

/// A new station commits the battery to a round trip over the checked
/// detour, including turns and gimbal sweeps. The reserve is separate.
struct FlightBudget {
  // The guard needs time for the inspection and the descent itself.
  static let touchdown = FlightGuardCore.returnPrice(travel: 0, landing: 14 + 6)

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

public actor DroneExplorer: DroneExploring {
  private var pass: WidePass?
  private var plan: MissionPlan?
  private var routeHome = [Point]()
  private var exhaustion = Double.infinity
  private var lastOrder: UInt64?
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
  private var returning = false, landing = false
  private var rescanUntil = 0.0
  private var air = AirSurvey()
  private var measuredAt = -Double.infinity
  private var feedbackAt = -Double.infinity
  private var positioning = false
  private var transit: DoorTransit?
  private var crossed = [Passage]()
  private var deferred = DeferredDoors()
  /// Confirmed additions whose outward transit was refused this sortie.
  /// Feed back to the guide. Never infer refusal from a temporary hover.
  public private(set) var refusedOpenings = Set<String>()
  public private(set) var doorwayHoverSeconds = 0.0
  public var airHoverSeconds: Double { air.seconds + doorwayHoverSeconds }
  private var levelUntil = 0.0
  private var padPass = PadPass()
  private var returnLooks = ReturnLooks()
  public private(set) var padTimeouts = 0
  public private(set) var awaitingGuardLanding = false
  private var finalLook = FinalLook()
  private var padWaitReason: String?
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
  public private(set) var homeRoute: ExplorerHomeRoute?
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

  private let overlap: TrackerOverlap?

  public init(trackerAware: Bool = true, overlap: TrackerOverlap? = nil) {
    self.trackerAware = trackerAware
    self.overlap = trackerAware ? overlap : nil
  }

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
    target = nil
    path = []
    pitches = []
  }

  public func returnBudget() async -> ReturnBudget { currentReturnBudget }

  /// Allows an isolated control tick to read the budget alongside its map
  /// without opening a suspension point between the two.
  public var currentReturnBudget: ReturnBudget {
    guard survey != nil, !routeHome.isEmpty, returnSeconds.isFinite else { return .noKnownWayHome }
    return .seconds(returnSeconds + passageReserve)
  }

  public func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) throws {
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
    if let rise = profile.fullStick?.takeOffExcursion, rise.isFinite, (0...10).contains(rise) {
      fresh.volume.launchRise = rise
    } else {
      fresh.volume.launchRise = 0
    }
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
    for mark in scan.exclusions {try fresh.volume.exclude(mark)}
    if let placement = scan.placementDepth {
      fresh.volume.measurePlacement(placement, floor: scan.launch.position.y - profile.halfExtents.y)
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
      for mark in data.exclusions ?? [] { try fresh.volume.exclude(mark) }
      pass?.observed = data.detail ?? Detail()
      fresh.sightings = data.sightings
      fresh.recount()
      visited = data.visited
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
    homeRoute = nil
    returnSeconds = FlightBudget.touchdown
    routeHome = [home]
    exhaustion = .infinity
    lastOrder = nil
    returning = false
    landing = false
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
    finalLook = FinalLook()
    padWaitReason = nil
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

  public func exclude(_ mark: ScanExclusion) throws {
    guard survey != nil else {throw DroneFailure.refused("No scan")}
    try survey?.volume.exclude(mark)
  }

  public func saved() throws -> Data {
    guard let launch, let survey else { throw DroneFailure.refused("No scan") }
    let data = try JSONEncoder().encode(
      Checkpoint(
        version: 1, launch: launch, space: survey.volume.space,
        sightings: survey.sightings, visited: visited, detail: pass?.observed, exclusions:Array(survey.volume.exclusions)))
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
    if pass != nil, let survey, survey.last != before {
      pass?.observed.observe(depth, map: survey.volume)
    }
  }

  /// LAND requests a guarded inspection. Only an aircraft demand or an
  /// acknowledged descent is irreversible. A predicted view, a timer or
  /// a stationary map alone can never command a discretionary descent.
  private func inspectPad(
    _ map: Volume, pose: PoseEstimate, body: Pose, profile: DroneProfile,
    telemetry: Telemetry, now: Double
  ) -> FlightWish {
    let p = body.position
    let hold = FlightWish(phase: .hover, gimbalPitch: PadView.pitch)
    let age = now - min(pose.time, telemetry.receivedAt)
    guard let launch, let camera = pose.camera, camera.sane, pose.forApproach(at: now),
      let height = telemetry.height, (0.5...2.2).contains(height),
      let pitch = telemetry.gimbalPitch, profile.gimbalRange.contains(pitch),
      let visual = pose.velocity, let fc = telemetry.velocity, fc.sane,
      let brake = profile.fullStick?.braking, brake > 0
    else {
      finalLook.cancel()
      return .init(phase: .hover, gimbalPitch: 0)
    }
    guard padPass.start(at: now, position: p, home: home, yaw: body.yaw, final: true)
    else { return hold }
    if padPass.expired(at: now) {
      finalLook.cancel()
      awaitingGuardLanding = false
      if (budget ?? 0) > returnSeconds + 70, !routeHome.isEmpty,
        pass?.strips.isEmpty != true
      {
        padPass.finish()
        drift = DriftControl()
        padTimeouts += 1
        pass?.resume(at: p, now: now)
        return anotherView(from: body, now: now)
      }
      // The guard handles reserve and aircraft demands independently.
      padWaitReason = "no full view before deadline"
      return hold
    }
    let lateral = hypot(home.x - p.x, home.z - p.z)
    let half = profile.halfExtents.length + 0.08
      + pose.sweepBound(age: age, speed: 0, braking: brake, wind: profile.wind)
    let box = Point(repeating: half)
    let bound = pose.positionBound(age: age)
    let centre = Point(p.x, map.padHeight, p.z)
    let speed = max(visual.length, fc.length) + hypot(0.05, 0.05)
    let stop = speed * (0.35 + age) + speed * speed / (2 * brake)
    guard half.isFinite, (0...0.5).contains(age), lateral < 0.10,
      abs(p.y - launch.position.y - height) <= bound + 0.05,
      map.landingShaft(at: p, halfExtents: box) != .blocked
    else {
      finalLook.cancel()
      padWaitReason = "alignment, height or shaft"
      return hold
    }
    let possible = PadView.possible(camera: camera, profile: profile, centre: centre,
      radius: half + stop, error: bound)
    let measured = asin(max(-1, min(1, camera.rotate([0,0,-1]).y)))
    let radius = finalLook.active ? 0.10 : 0.06
    if finalLook.ask(at: now, height: min(height, p.y - launch.position.y),
      aligned: lateral < radius && height <= 1.5
        && p.y - map.padHeight <= 1.5 && measured <= -Double.pi / 4,
      possible: possible, pitch: pitch)
    {
      awaitingGuardLanding = true
      padWaitReason = "awaiting guarded exposure"
      return .init(phase: .land, gimbalPitch: PadView.pitch)
    }
    awaitingGuardLanding = false
    // Stop at 1.48 m above ground, allowing for the launch body offset.
    // Recheck the complete outward and reverse leg before every climb.
    let rise = min(1.48 - (p.y - map.padHeight), 1.48 - height)
    if (height < 1.28 || !possible), rise > 0.025 {
      let above = p + Point(0, rise, 0)
      guard map.clear(p, above, box), map.clear(above, p, box) else {
        padWaitReason = "climb blocked"
        return hold
      }
      padWaitReason = "climb for full footprint"
      return .init(phase: .goHome, velocity: [0, min(0.16, rise), 0], gimbalPitch: PadView.pitch)
    }
    padWaitReason = possible ? "waiting for approach pitch" : "footprint clipped"
    return hold
  }

  private func anotherView(from body: Pose, now: Double) -> FlightWish {
    levelUntil = now + 10
    finalLook = FinalLook()
    padWaitReason = nil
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

  private func headHome() {
    if !returning {
      returning = true
      target = nil
      path = []
      pitches = []
      closest = .infinity
    }
  }

  private func land() -> FlightWish {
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

  /// Optional feedback from the decision on this tick. The guard owns
  /// the estimate. Its value can only shorten a measurement wait.
  public func observeGuard(_ reason: FlightGuardCore.Reason, at time: Double, windAllowance: Double)
  {
    guard let profile, time.isFinite, time == lastTime, time > feedbackAt else { return }
    feedbackAt = time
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

  private func doorway(
    _ request: FlightWish, pose: PoseEstimate, telemetry: Telemetry,
    now: Double, profile: DroneProfile, map: Volume
  ) -> FlightWish? {
    guard let p = pose.body?.position, pose.source == .camera, pose.camera != nil,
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
      guard opening.isOpen(in: map, plan?.mission, goingHome: goingHome),
        !deferred.blocks(from: p, to: next, at: now),
        goingHome || (budget ?? 0) > returnSeconds + 2 * DoorTransit.allowance + 50
      else {
        return skip(opening, at: now, goingHome: goingHome)
      }
      transit = DoorTransit(opening, at: now, overlap: goingHome ? nil : overlap)
      guidance.passage = nil
      drift = DriftControl()
    }
    guard var crossing = transit else { return nil }
    sinceProgress = now
    let held = crossing.seconds
    var result = crossing.request(
      map: map, pose: pose, telemetry: telemetry,
      profile: profile, now: now, measured: (0...0.15).contains(now - measuredAt),
      field: survey?.landmarks)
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
      headHome()
      return .init(phase: .land, gimbalPitch: PadView.pitch)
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
    // Clamp at the public boundary too, including early returns and
    // recovery. Only the guard can drive the final vertical exposure.
    let result = planWish(pose: pose, telemetry: t, now: now).keepingWalls()
    // Check the final shaped direction and gimbal request together.
    // Do not obstruct recovery, a return, or a committed straight crossing.
    if let overlap, !returning, pass?.returning != true, transit == nil,
      !positioning, !seekingLock, !padPass.active, pose.forApproach(at: now),
      result.phase == .turn || result.phase == .explore,
      let field = survey?.landmarks, let camera = pose.camera, let profile,
      !overlap.permits(result, camera: camera, field: field, lens: profile.lens)
    {
      drift.brake()
      sentMove = false
      return .init(phase: .hover)
    }
    return result
  }

  private func planWish(pose: PoseEstimate, telemetry t: Telemetry, now: Double) -> FlightWish {
    awaitingGuardLanding = false
    padWaitReason = nil
    homeRoute = nil
    positioning = false
    sentMove = false
    let previous = lastPose?.time
    var wish = navigate(pose: pose, telemetry: t, now: now)
    if wish.phase == .land { return wish }
    let inbound = returning || pass?.returning == true || inspectingPad
    let nearHome = (pose.body ?? lastPose?.body).map {
      hypot($0.position.x - home.x, $0.position.z - home.z) <= 1.5
    } ?? false
    if trackerAware && inbound && (nearHome || inspectingPad) && !landing && wish.phase != .done,
      !pose.usableLock || (pose.camera != nil && (!pose.forApproach(at: now) || pose.camera?.sane != true))
    {
      finalLook.cancel()
      camera = PassCamera()
      return .init(phase: .hover, gimbalPitch: 0)
    }
    guard trackerAware, let survey, let profile, let body = pose.body, lastPose == pose,
      !landing, wish.phase != .done, wish.phase != .hover || wish.gimbalPitch != nil
    else { return wish }
    if let previous, pose.time > previous { interval = pose.time - previous }
    if transit != nil
      && (pose.camera == nil || !pose.forApproach(at: now))
    {
      return .init(phase: .hover)
    }
    if steeringGoal != goalPosition {
      steeringGoal = goalPosition
      guidance.bearing = BearingCommitment()
    }
    let crossing = doorway(
      wish, pose: pose, telemetry: t, now: now, profile: profile, map: survey.volume)
    if let crossing {
      wish = crossing
      if wish.phase == .land || wish.phase == .hover { return wish }
    }
    let finalApproach = inbound && pose.camera != nil && crossing == nil && transit == nil
      && hypot(body.position.x - home.x, body.position.z - home.z) <= 1.5
      && (inspectingPad || path.count <= 1)
    let stage = cameraPass(at: body.position, wish: wish, profile: profile)
    // Score the same pitch we intend to fly. Neither a map refresh nor a
    // recovery request can substitute another pitch mid-pass.
    if let stage { wish.gimbalPitch = stage.pitch }
    if crossing == nil && !positioning && !padPass.active && !inspectingPad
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
        canDetour: !returning && pass?.returning != true && (budget ?? 0) > returnSeconds + 32,
        crossingSpeed: DriftControl.cruise, profile: pass == nil ? nil : profile)
    }
    if finalApproach {
      wish = PadView.approach(wish, body: body, home: home)
    }
    if pose.source == .camera, pose.camera != nil || !pose.forRecovery(at: now) {
      let requested = wish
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
      if wish.phase == .hover, transit == nil, !padPass.active, !positioning,
        profile.simulated, pose.forApproach(at: now),
        let alternative = response.transition(
          requested, waited: drift.waited(at: now),
          visual: pose.velocity, controller: controller, sigma: pose.velocityError, now: now,
          prove: prove)
      {
        wish = alternative
      }
      if let transit { wish = transit.constrain(wish) }
      if drift.expired && transit != nil {
        transit?.refuse(at: now)
      } else if drift.expired && positioning {
        air.stop()
      } else if drift.expired && padPass.active {
        if !padPass.final {
          padPass.finish()
          levelUntil = now + 10
        }
      } else if drift.expired {
        // Do not spend a battery cycling through rejected starts. Recheck
        // the route home. The landing proof is still independent.
        if pass != nil { pass?.returning = true } else { headHome() }
        regroup = false
        // Retain progress on a return leg. Re-inserting the first
        // waypoint on every failed start would reset the stall clock.
      }
    } else {
      drift = DriftControl()
    }
    sentMove = wish.velocity.length > 0
    if finalApproach {
      // The guard drives the final, time-limited steep exposure. Keep
      // the oblique target steady through stops and repeated ticks.
      camera = PassCamera()
      wish.gimbalPitch = PadView.pitch
      return wish
    }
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
    if levelUntil > 0 { return (.level, 0) }
    guard let goal = goalPosition else { return nil }
    if padPass.active && !padPass.final { return (.sampling, padPass.pitch) }
    if inspectingPad
      || (pass?.returning == true
        && (camera.pass == .pad
          || (wish.phase == .hover && (point - (pass?.home ?? home)).length < 0.12)))
    {
      return (.pad, PadView.pitch)
    }
    if returning || pass?.returning == true { return (.home, -0.12) }
    if let pass {
      return (.strip(goal), pass.lanes.count > 1 ? -0.08 : (pass.near ? PassCamera.wallLimit : -0.82))
    }
    return PassCamera.view(
      goal: goal, travelling: !path.isEmpty,
      pitch: visited.isEmpty ? 0 : (target?.pitch ?? 0))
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
        ? .init(phase: .done) : land()
    }
    guard let profile, survey != nil, now.isFinite, now >= 0, now >= lastTime else { return hover }
    lastTime = now
    guard t.receivedAt >= lastTelemetry, (0...0.5).contains(now - t.receivedAt) else {
      return hover
    }
    if let order = t.sourceOrder, let old = lastOrder, order < old { return hover }
    lastOrder = t.sourceOrder ?? lastOrder
    lastTelemetry = t.receivedAt
    if t.landingDemanded || t.flight == .landing || t.batteryCritical || t.landingReason != nil {
      return land()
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
        return now - first >= 2 ? land() : hover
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
    if started == nil {
      started = now
      sinceProgress = now
      target = .init(position: p, yaw: body.yaw, pitch: 0, score: 0)
    }
    let reserve = max(15, 0.2 * profile.flightSeconds)
    exhaustion = min(exhaustion, now + profile.flightSeconds * percent / 100)
    let remaining = exhaustion - now - reserve - passageReserve
    budget = max(0, remaining)
    let age = now - min(t.receivedAt, pose.time)
    func updatePrice() {
      let descent = abs((routeHome.last ?? home).y - home.y) / 0.18
      let quote = FlightBudget.price(path: routeHome, pose: pose, age: age, map: map,
        profile: profile, landing: FlightBudget.touchdown + descent)
      homeRoute = quote?.proposal
      returnSeconds = quote?.total ?? .infinity
    }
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
        updatePrice()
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
        field: trackerAware ? survey.landmarks : nil, observationAge: age)
      path =
        pass.returning
        ? Array(pass.breadcrumb.reversed())
        : pass.lanes.map { Point($0.x, pass.desiredHeight, $0.y) }
      self.pass = pass
      returnSeconds = pass.countdown
      homeRoute = pass.quote?.proposal
      routeHome = Array(pass.breadcrumb.reversed())
      if inspectingPad || pass.atPad(p) {
        inspectingPad = true
        return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
      }
      return result
    }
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
      // Keep the already proved route.
    } else if let above = map.padApproach(from: p, home: home, box: box) {
      routeHome = [above]
    } else if map.clear(p, home, box) {
      routeHome = [home]
    } else {
      routeHome =
        (p - home).length < 5
        ? Routes(map: map, box: box, from: p, home: home).path(to: home) : []
      if routeHome.isEmpty { routeHome = map.fineReturn(from: p, to: home, box: box) }
      if routeHome.isEmpty { return .init(phase: .hover, gimbalPitch: PadView.pitch) }
    }
    updatePrice()
    guard returnSeconds.isFinite else { return hover }
    // Reserve half the usable confidence interval (0.5...1) for
    // re-localization and the checked return. Never translate on weak lock.
    if inspectingPad {
      return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
    }
    if trackerAware && pose.camera != nil && !pose.forApproach(at: now) {
      headHome()
    } else if !pose.forApproach(at: now) {
      if reacquireUntil == 0 { reacquireUntil = now + 1.5 }
      if now < reacquireUntil {
        let familiar = visited.last ?? home
        let bearing = atan2(familiar.x - p.x, p.z - familiar.z)
        return .init(
          phase: .turn, turn: max(-0.6, min(0.6, wrapped(bearing - body.yaw))), gimbalPitch: -0.45)
      }
      headHome()
    } else {
      reacquireUntil = 0
    }
    if remaining <= returnSeconds + 15 { headHome() }
    if transit != nil { return .init(phase: returning ? .goHome : .explore) }
    // At the edge of measured air a new station search can be empty
    // even though the verified way back still works. Replan once from
    // the centre after each successful visit. Never cancel a mandatory
    // return, or spend the reserve on a second look.
    if returning && regroup && (p - home).length < 0.10 && !inspectingPad {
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
        || (hypot(home.x - p.x, home.z - p.z) < 0.06 && (0.65...1.5).contains(p.y - map.padHeight))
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
    if now - sinceProgress > 10 {
      if returning {
        // No four-centimetre progress in ten seconds. At the pad,
        // acquire new stereo. Elsewhere ask for guarded diversion.
        if (Point(home.x, p.y, home.z) - p).length < 0.10 {
          inspectingPad = true
          return inspectPad(map, pose: pose, body: body, profile: profile, telemetry: t, now: now)
        }
        if trackerAware, crossed.isEmpty, !inspectingPad,
          returnLooks.take(
            pose: pose, now: now, home: home, map: map, box: box, spare: remaining - returnSeconds)
        {
          drift = DriftControl()
          routeHome = [home]
          return anotherView(from: body, now: now)
        }
        awaitingGuardLanding = true
        return .init(phase: .land, gimbalPitch: PadView.pitch)
      }
      headHome()
      sinceProgress = now
    }

    if !returning, let view = target, path.isEmpty {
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
        headHome()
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
      if remaining < returnSeconds + 50 { headHome() }
      if !returning {
        // A photographic station is useful only if the controller can
        // actually settle there. Include wind and velocity uncertainty
        // even at the last slow approach, including at a body corner.
        path = []
        // If the cruise search is exhausted, try a settling approach on
        // fresh telemetry. Never assume a younger fix than the one in hand.
        // A later, older frame still has to clear the guard's current sweep.
        let age = now - min(pose.time, t.receivedAt)
        for slow in [false, true] {
          let settled = pose.sweepBound(
            age: slow ? age : max(0.16, age), speed: slow ? 0.05 : 0.1,
            braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
          guard settled.isFinite else { return hover }
          let station = Point(radius, profile.halfExtents.y, radius) + 0.08 + settled
          let routes = Routes(map: map, box: station, from: p, home: home)
          if let next = routes.best(
            survey: survey, visited: visited, returnPath: routeHome,
            seconds: remaining - returnSeconds, infill: slow,
            lens: trackerAware ? profile.lens : nil, currentBound: pose.positionBound(age: age),
            deferred: deferred, now: now, overlap: overlap, camera: pose.camera)
          {
            path = routes.path(to: next.position)
            if !path.isEmpty {
              slowLeg = slow
              guidance.arcStart = nil
              target = next
              routeHome = map.clear(p, home, station) ? [p, home] : [p] + routeHome
            }
          }
          if !path.isEmpty { break }
        }
        if path.isEmpty && remaining > returnSeconds + 100 && (p - home).length > 0.5 {
          regroup = true
        }
        if path.isEmpty
          || !FlightBudget.canSurvey(
            remaining: remaining, returnSeconds: returnSeconds,
            detour: FlightBudget.travel(from: p, path: path))
        {
          headHome()
        }
      }
      if returning { path = routeHome }
      closest = .infinity
    }
    guard let node = path.first else { return hover }
    let delta = node - p
    let distance = delta.length
    if distance < closest - 0.04 {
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
          return .init(phase: .hover, gimbalPitch: PadView.pitch)
        }
        rescanUntil = now + 0.5
        return .init(phase: .turn, turn: 0.9, gimbalPitch: PadView.pitch)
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
