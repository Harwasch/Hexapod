@testable import DroneExplore
import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Integer schedule in milliseconds. The aircraft clock advances only at guard ticks.
// Every packet consumes a draw, including packets after a loss within the same IDR.
struct LinkBudget: Codable, Equatable {
  var camera = Trial.int("camera_ms"), radio: Int, decode = Trial.int("decode_ms"), track: Int, packets: Int, lost: Int
  var received: Int { camera + radio }
  var complete: Int { received + decode + track }

  init(bytes: Int, seed: inout UInt64) {
    func draw() -> Int {
      seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
      return Int(seed >> 32)
    }
    radio = Trial.int("radio_min") + draw() % (Trial.int("radio_span") + 1)
    track = Trial.int("track_min") + draw() % (Trial.int("track_span") + 1)
    let payload = Trial.int("packet_bytes")
    packets = (bytes + payload - 1) / payload
    lost = 0
    for _ in 0..<packets where draw() % 1000 < Trial.int("loss_per_mille") { lost += 1 }
  }
}

extension Codec {
  func read(_ n: Int) throws -> Data {
    var bytes = Data()
    while bytes.count < n {
      guard let more = try receive.fileHandleForReading.read(upToCount: n - bytes.count),
        !more.isEmpty
      else {
        throw DroneFailure.notConnected
      }
      bytes += more
    }
    return bytes
  }

  func roundtrip(_ frame: CameraFrame) throws -> (Int, CameraFrame?) {
    try original?.write(contentsOf: Data(frame.luma))
    try send.fileHandleForWriting.write(contentsOf: Data(frame.rgb!))
    let header = try read(5)
    let size = Int(
      header.prefix(4).enumerated().reduce(0) { $0 | (Int($1.element) << (8 * $1.offset)) })
    guard header[4] == 1 else { return (size, nil) }
    var decoded = frame
    decoded.rgb = nil
    decoded.luma = Array(try read(frame.width * frame.height))
    if colour { decoded.rgb = Array(try read(frame.width * frame.height * 3)) }
    return (size, decoded)
  }
}

private final class Observation: Sendable {
  let pose: PoseEstimate
  let landmarks: Int?
  let depth: DepthView?
  init(_ pose: PoseEstimate, _ count: Int?, _ depth: DepthView?) {
    self.pose = pose
    self.landmarks = count
    self.depth = depth
  }
}

private final class Snapshot: Sendable {
  let state: SimulationState
  let air: Trial.Air?
  init(_ state: SimulationState, air: Trial.Air?) {
    self.state = state
    self.air = air
  }
}

extension SimulatedDrone {
  @inline(never)
  fileprivate func stepSnapshot(_ dt: Double) -> Snapshot {
    let state = advance(by: dt)
    #if SORTIE_LEGACY_PLANT
      return Snapshot(state, air: nil)
    #else
      return Snapshot(state, air: residual)
    #endif
  }
}

/// The place, held by reference in every async function of the pilot.
final class Stage: Sendable {
  let site: Site
  init(_ site: Site) { self.site = site }
  @inline(never)
  init(_ name: String, seed: UInt64, layout: Int) throws {
    site = try Site(name, seed: seed, layout: layout)
  }
}

extension DroneTracker {
  @inline(never)
  fileprivate func begin(_ start: LossFlight.Prepared, for drone: SimulatedDrone) throws {
    try begin(scan: start.scan.padSpin, profile: drone.profile)
  }
}

private final class InputFrame: Sendable {
  let frame: CameraFrame
  let telemetry: Telemetry?
  init(_ frame: CameraFrame, _ telemetry: Telemetry?) {
    self.frame = frame
    self.telemetry = telemetry
  }
}

extension DroneTracker {
  @inline(never)
  fileprivate func observe(_ input: InputFrame) -> Observation {
    let pose = track(input.frame, telemetry: input.telemetry)
    return Observation(pose, mapStats.map { Int($0.landmarks) }, takeDepth())
  }
}

private struct Fix: Encodable {
  let time: Double
  let state: PoseEstimate.State
  let lock: Bool
  let body: Pose?
  let error, bound, sigma: Double?
  let confidence: Double
  let landmarks: Int?
  init(_ estimate: PoseEstimate, _ exposure: Exposure, _ landmarks: Int?) {
    time = estimate.time
    state = estimate.state
    lock = estimate.usableLock
    body = estimate.body
    error = estimate.body.map { ($0.position - exposure.body.position).norm }
    bound = lock ? estimate.positionBound(age: 0) : nil
    sigma = estimate.error.isFinite ? estimate.error : nil
    confidence = estimate.confidence
    self.landmarks = landmarks
  }
}

// Read-only evidence after a blocked launch. These are lower bounds on
// FlightGuard's sweeps, omitting tilt-independent drift and direction spread.
// Failure is informative. Success cannot authorise takeoff.
struct LaunchProbe: Encodable {
  let rise, unexpanded, expanded, margin: Double
  let visualVelocity: P?
  let brakeDistance, brakeTravel: Double

  init?(map: any FreeSpace, pose: PoseEstimate, age: Double, profile: DroneProfile) {
    guard let body = pose.body, pose.usableLock, (0...0.5).contains(age),
      let full = profile.fullStick, let braking = full.braking,
      let excursion = full.takeOffExcursion
    else { return nil }
    let r = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let y = profile.halfExtents.y
    let axis = body.rotate(P(0, 1, 0))
    let tilt = hypot(axis.x, axis.z)
    let base = P(r + y * tilt, y + r * tilt, r + y * tilt)
    let up = P(0, 1, 0)
    func travel(_ direction: P, _ distance: Double, _ extra: Double) -> Double {
      map.freeTravel(
        from: body.position, along: direction, halfExtents: base + extra, limit: distance)
    }
    rise = excursion
    margin = 0.08 + pose.sweepBound(age: age, speed: 0, braking: braking, wind: profile.wind)
    unexpanded = travel(up, rise, 0.08)
    expanded = travel(up, rise, margin)
    visualVelocity = pose.velocity
    if let v = pose.velocity, v.norm > 0 {
      brakeDistance = (0.35 + age) * v.norm + v.norm * v.norm / (2 * braking)
      brakeTravel = travel(v / v.norm, brakeDistance, margin)
    } else {
      brakeDistance = 0
      brakeTravel = 0
    }
  }
}

private struct Picture: Encodable {
  let positionWarning = PositionNotice.warning
  let n: Int
  let sensor: SensorReading
  let time: Double
  let body, camera: Pose
  let flight: Telemetry.Flight
  let glare: Bool
  let link: LinkBudget
  let bytes: Int
  let decoded: Bool
  var direct: Fix?
  let readings = AircraftReadings.Mode.selected.rawValue
  let rawTelemetry: Telemetry
  var telemetry: Telemetry?
  var fix: Fix?
  var evaluated: Double?
  var phase, reason, action: String?
  var sticks: Sticks?
  var turn: Double?
  var velocity: P?
  var clearance: Bool?
  var launchProbe: LaunchProbe?
  var refusal: Refusal?
  var depth: DepthAudit?
  var air: Air?
  var pitch: Double?
  var landing: Bool?
}

// Keep the aligned pose and telemetry payload off Swift 6.2 suspension frames.
private final class Pending {
  init(row: Picture, frame: CameraFrame?, exposure: Exposure, due: Int) {
    self.row = row
    self.frame = frame
    self.exposure = exposure
    self.due = due
  }
  var perfectDepth: DepthView?
  var row: Picture
  var frame: CameraFrame?
  let exposure: Exposure
  let due: Int
}

private struct Outcome: Encodable {
  let positionWarning = PositionNotice.warning
  let assumptions = Trial.record
  var upperLimit: UpperPlace?
  var doorWind: DoorWind.Spec?
  var triggered: DoorWind.Trigger?
  var air: Trial.Air?
  var ceiling: String?
  var reachable: ReachScore.Report?
  var blur: PairBlur.Report?
  var tourRoute: String?
  var cameraPixels, shots, tourViews, tourVisited: Int?
  var tourEnd: String?
  var tourSkipped, horizontalViews: Int?
  var sealedCells: Int?
  var union: TourHistory.Union?
  var reserveReturn: Bool?
  let readings = AircraftReadings.Mode.selected.rawValue
  let requestedSeconds = Int(ProcessInfo.processInfo.environment["SORTIE_SECONDS"] ?? "750")
  let tracker = "DroneTracker"
  let seed: UInt64
  let launch: Double?
  let time: Double
  let landed, contact: Bool
  let remaining: Double?
  let coarse, close, landingError: Double
  let surface: Double?
  let room: RoomCoverage.RoomScore?
  let last: String
  let truncated: Bool
  let delivery: String
}

// Host timings affect delivery only in the explicit planner-delay experiment.
final class LossFlight {
  private let ceiling: Ceiling?
  private let rays: CeilingRays?
  #if SORTIE_GUIDED
    private var guided: Guided?
  #endif
  private var idealMotion = CeilingMotion()
  private var tour: Tour?
  private var history: TourHistory?
  private var scoringMission: Mission?
  private var scored = [Pose]()
  private var motion = PairBlur.Capture()
  private var sealedCells: Int?
  private var reserveReturn = false
  private var shots = 0
  private let site: Site, directory: String
  private let codec: Codec
  private var sensor: VirtualCamera
  private var seed: UInt64
  private let main: DroneTracker, raw = DroneTracker()
  private let drone: SimulatedDrone
  private let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  private var guardCore: FlightGuardCore
  private var latest = PoseEstimate(time: 0, state: .searching)
  private var pending = [Pending]()
  private var launch: Double?
  private let scanReady: Bool
  private var plan: Footprint
  private var room: RoomCoverage?
  private var surface: Surface?
  private let encoder = JSONEncoder()
  private let audit = Audit()
  private let metre: MetreLog?
  private let direction: DirectionLog?
  private let person: LandingPerson?
  #if SORTIE_PEOPLE
    private let occupants: PeopleAudit?
  #endif
  private let mode: DeliveryMode
  private var order = PhoneOrder()
  private let planner: PlannerClock
  private let proofs: UpperPlace?
  private let doorWind: DoorWind?
  #if SORTIE_ROUTE || SORTIE_GROUND
    private let postWish = true
  #else
    private let postWish = false
  #endif
  private let journey: Journey?
  #if SORTIE_OPENINGS
    private var owner: RoomOwner?
  #endif
  #if SORTIE_GROUND
    private var ground: LandingCheck?
    private var lastClear: (time: Double, square: SIMD3<Double>)?
    private var seekingPad = false
  #endif

  // The initial scan and the site it was taken at, off the async frame.
  fileprivate final class Prepared: Sendable {
    let site: Site
    let scan: SpinScan
    let ready: Bool
    init(_ site: Site, _ scan: SpinScan, ready: Bool) {
      self.site = site
      self.scan = scan
      self.ready = ready
    }
  }

  // Resolve the actual launch before creating the aircraft or confirming
  // any mission. Both the map and tracker must start with this scan.
  // Swift 6.2 under-allocated the frame of `fly` by one pointer when the
  // aligned scan and site stayed in it across an await. Keep them in this
  // synchronous step and hand over a reference.
  @inline(never)
  private static func prepare(
    _ stage: Stage, directory: String, tracker: isolated DroneTracker
  ) throws -> Prepared {
    let initial = stage.site
    guard let value = ProcessInfo.processInfo.environment["SORTIE_SCAN_PERSON"] else {
      let scan = initial.spin()
      try tracker.begin(scan: scan.padSpin, profile: SimulatedWorld.profile)
      return Prepared(try initial.placed(for: scan), scan, ready: true)
    }
    guard let policy = ScanPerson.Policy(rawValue: value) else {
      throw DroneFailure.refused("Invalid phone scan policy")
    }
    let (scan, record) = try ScanPerson.prepare(
      initial, policy: policy, tracker: tracker, profile: SimulatedWorld.profile)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    try encoder.encode(record).write(to: URL(fileURLWithPath: directory + "/scan.json"))
    return Prepared(try initial.placed(for: scan), scan, ready: record.ready)
  }

  static func fly(_ stage: Stage, directory: String, python: String, script: String) async throws {
    let main = DroneTracker()
    let start = try await prepare(stage, directory: directory, tracker: main)
    let flight = try LossFlight(
      start, directory: directory, python: python, script: script, tracker: main)
    try await flight.run(start)
  }

  @inline(never)
  private init(
    _ start: Prepared, directory: String, python: String, script: String, tracker: DroneTracker
  ) throws {
    let site = start.site
    guard
      let mode = DeliveryMode(
        rawValue: ProcessInfo.processInfo.environment["SORTIE_MODE"] ?? "phone")
    else {
      throw DroneFailure.refused("Unknown delivery mode")
    }
    let arm = try Ceiling.selected()
    ceiling = arm
    proofs = try UpperPlace.selected(arm)
    rays = arm?.depth == true ? CeilingRays(moving: site.world.home >= 8) : nil
    journey = try Journey(directory)
    self.mode = mode
    planner = try PlannerClock()
    doorWind = try DoorWind.selected(seed: site.world.seed)
    guard doorWind == nil || (arm == nil && !planner.charging && mode == .phone)
    else { throw DroneFailure.refused("Separate door wind flight required") }
    guard !planner.charging || (mode == .phone && arm?.standIn != true && journey == nil)
    else { throw DroneFailure.refused("Planner timing requires a guarded phone flight") }
    main = tracker
    scanReady = start.ready
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    self.site = site
    #if SORTIE_GUIDED
      if let fixture = site.fixtureRoute {
        guided = Guided(fixture.stops)
        try encoder.encode(fixture.record).write(to: URL(fileURLWithPath: directory + "/route.json"))
      }
    #endif
    #if SORTIE_PEOPLE
      occupants = PeopleAudit(site.world)
    #endif
    self.directory = directory
    var aircraftWorld = site.world
    if let profile = ProcessInfo.processInfo.environment["SORTIE_DRAUGHT"] {
      #if SORTIE_DRAUGHT
        struct Slip: Decodable {
          let speed, start: Double
          let degrees, gust, period: Double?
        }
        let s = try JSONDecoder().decode(Slip.self, from: Data(profile.utf8))
        aircraftWorld.residual = try ResidualDraught(
          speed: s.speed, start: s.start, degrees: s.degrees, gust: s.gust, period: s.period)
      #else
        throw DroneFailure.refused("Simulator lacks residual draught")
      #endif
    }
    metre = try MetreLog(directory)
    person = try ProcessInfo.processInfo.environment["SORTIE_LAND_PERSON"].map(LandingPerson.init)
    direction = try DirectionLog(directory, site: site)
    sensor = try VirtualCamera(
      seed: site.world.seed, without: ProcessInfo.processInfo.environment["SORTIE_WITHOUT"] ?? "")
    #if SORTIE_GROUND || SORTIE_OPENINGS
      codec = try Codec(direction == nil ? directory : "-", python, script, colour: true)
    #else
      codec = try Codec(direction == nil ? directory : "-", python, script)
    #endif
    seed = site.world.seed
    drone = SimulatedDrone(world: aircraftWorld, clock: .virtual)
    #if SORTIE_GROUND
      guardCore = FlightGuardCore(profile: drone.profile, controls: controls, padPicture: .required)
    #else
      guardCore = FlightGuardCore(profile: drone.profile, controls: controls)
    #endif
    plan = Footprint(site.unoccupied)
    surface = site.world.home < 8 ? Surface(site.unoccupied) : nil
  }

  private func confirm() throws -> Mission {
    #if SORTIE_OPENINGS
      guard journey == nil, direction != nil, mode == .phone else {
        throw DroneFailure.refused("Expected a single room mission")
      }
      let area = Area(site.startingRoom)
    #else
      let area = Area(site.lot)
    #endif
    let draft =
      try journey?.draft(site)
      ?? Mission(
        scan: [area], mayFly: [area], avoid: site.avoid.map { Area($0) },
        launches: [site.world.launch.position],
        detail: site.world.home == 8 ? .overview : .standard,
        heightLimit: site.world.space.ceiling)
    guard let shown = guardCore.previewMission(draft, at: 0),
      let mission = guardCore.confirmByPersonPress(shown, current: draft, using: controls, at: 0.1)
    else { throw DroneFailure.refused("Site") }
    return mission
  }

  @inline(never)
  private func capture(_ tick: Int) throws -> InputFrame {
    let state = snapshot.state
    let exposure = state.truth
    // Calibration mismatch affects the live camera. Scoring keeps the frozen file lens.
    let lens = Lens(fx: Trial.value("fx"), fy: Trial.value("fy"), cx: Trial.value("cx"),
      cy: Trial.value("cy"), calibrated: true)
    var image = exposure.world.render(camera: exposure.camera, lens: lens, time: exposure.time)
    image.picture.lens = SimulatedWorld.lens
    image.depth.lens = SimulatedWorld.lens
    shots += 1
    let (original, reading) = try sensor.expose(
      image, outdoor: site.world.wind != .zero)
    let (bytes, decoded) = try codec.roundtrip(original)
    let link = LinkBudget(bytes: bytes, seed: &seed)
    let row = Picture(
      n: tick / 2, sensor: reading, time: state.now, body: exposure.body, camera: exposure.camera,
      flight: state.flight, glare: exposure.glare, link: link, bytes: bytes,
      decoded: decoded != nil,
      direct: nil, rawTelemetry: state.telemetry)
    let blackout = tick >= 100 && ((tick - 100) % 200) * 50 < Trial.int("gap_ms")
    var frame = link.lost == 0 && !blackout ? decoded : nil
    #if SORTIE_PEOPLE
      occupants?.picture(exposure, frame: original, airborne: state.flight != .grounded,
        delivered: frame != nil)
    #endif
    try journey?.picture(tick / 2, state: state, bytes: bytes, delivered: frame != nil)
    frame?.time = state.now + Double(link.received) / 1000
    // Increasing latency can reorder completion. Preserve serial phone processing.
    let due = max(tick + (link.complete + 49) / 50, (pending.last?.due ?? tick) + 1)
    pending.append(Pending(row: row, frame: frame, exposure: exposure, due: due))
    if direction == nil && state.flight == .flying && tick % 6 == 0 {
      plan.observe(exposure)
      room?.observe(exposure)
      surface?.observe(exposure)
    }
    if rays != nil || ceiling == .distance, frame != nil {
      var depth = image.depth
      depth.positionBound = 0
      pending.last?.perfectDepth = depth
    }
    return InputFrame(original, state.telemetry)
  }

  // A read-only geometry diagnostic after a refusal. Never feed a different
  // uncertainty, map answer or alternate decision into the real guard.
  private func tight(_ map: any FreeSpace, _ wish: FlightWish, _ state: SimulationState) -> Bool {
    guard latest.usableLock, let p = latest.body?.position else { return false }
    let profile = drone.profile
    let r = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let box = P(r, profile.halfExtents.y, r) + 0.08
    let age = state.now - min(latest.time, state.telemetry.receivedAt)
    let uncertainty = latest.sweepBound(
      age: age, speed: 0, braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    let v = wish.velocity
    let direction = v.norm > 0 ? v / v.norm : P(0, 1, 0)
    func fits(_ half: P) -> Bool {
      map.freeTravel(from: p, along: direction, halfExtents: half, limit: 0.001) == 0.001
    }
    return fits(box) && !fits(box + uncertainty)
  }

  @inline(never)
  private func delivery(_ i: Int) -> InputFrame? {
    if let last = pending.last, FlightSample.samplesMotion(picture: last.row.n, tick: i) {
      last.row.telemetry = ceiling?.fix == true
        ? Ceiling.motion(snapshot.state.telemetry, at: last.exposure) : snapshot.state.telemetry
    }
    guard let item = pending.first, item.due == i, let frame = item.frame else { return nil }
    return InputFrame(frame, item.row.telemetry)
  }

  private var previousHeading: (Double, Double)?
  private var trialSeed: UInt64 = 0

  // Stress the received result, never the tracking algorithm or its error claim.
  private func received(_ input: Observation, sequence: Int) -> Observation {
    guard ceiling?.fix != true else { return input }
    let drift = Trial.value("pose_drift"), scale = Trial.value("pose_scale")
    let noise = Trial.value("depth_noise"), loss = Trial.value("turn_dropout")
    guard drift != 0 || scale != 1 || noise != 0 || loss != 0 else { return input }
    var pose = input.pose
    guard let body = pose.body else { return input }
    let v = body.rotate([0, 0, -1])
    let yaw = atan2(v.x, -v.z)
    let prior = previousHeading
    previousHeading = (yaw, pose.time)
    if let (angle, time) = prior, pose.time > time,
      abs(atan2(sin(yaw - angle), cos(yaw - angle))) > 0.5 * (pose.time - time)
    {
      let draw = (UInt64(sequence) &+ site.world.seed) &* 11400714819323198485
      if Double(draw >> 11) / 9007199254740992 < loss {
        return Observation(PoseEstimate(time: pose.time, state: .lost), nil, nil)
      }
    }
    var depth = input.depth
    let delta = (body.position - site.world.launch.position) * (scale - 1)
      + P(drift * pose.time, 0, 0)
    pose.body?.position += delta
    pose.camera?.position += delta
    if var d = depth {
      d.camera.position += delta
      if noise > 0 {
        for i in d.metres.indices where d.metres[i] > 0 {
          trialSeed = trialSeed &* 6364136223846793005 &+ 1442695040888963407
          d.metres[i] *= Float(1 + noise * (Double(trialSeed >> 11) / 4503599627370496 - 1))
        }
      }
      depth = d
    }
    return Observation(pose, input.landmarks, depth)
  }

  @inline(never)
  private func tick(_ i: Int, result: Observation?, applied: Bool, explorer: isolated DroneExplorer)
    throws -> FlightGuardCore.Decision
  {
    let state = snapshot.state
    let arriving = pending.first?.due == i ? pending.removeFirst() : nil
    let result = result.map { received($0, sequence: i) }
    planner.poll(i, now: state.now, latest: latest, newFrame: result != nil, order: &order)
    var submitted, mapped: DepthView?
    if let result, let item = arriving, let frame = item.frame {
      var estimate = ceiling?.fix == true
        ? Ceiling.estimate(item.exposure, time: frame.time, arriving: state.truth.velocity)
        : result.pose
      proofs?.offer(&estimate, exposure: item.exposure, n: item.row.n)
      item.row.fix = Fix(estimate, item.exposure, result.landmarks)
      latest =
        mode == .phone && !FlightSample.registered(estimate, frame: frame)
        ? PoseEstimate(time: frame.time, state: .lost) : estimate
      var measured = result.depth
      if ceiling?.fix == true, measured?.time == frame.time {
        measured?.camera = item.exposure.camera
        measured?.positionBound = latest.positionBound(age: 0)
      }
      submitted = (rays == nil ? nil : item.perfectDepth) ?? (mode == .legacy
        ? measured : FlightSample.registeredDepth(measured, pose: latest, frame: frame))
      try journey?.register(item.row.n, frame: frame, pose: latest, telemetry: item.row.telemetry)
      mapped = ceiling.map {
        $0.mapped(submitted, ideal: item.perfectDepth, pose: latest, exposure: item.exposure,
          frame: frame)
      } ?? submitted
      if planner.busy {
        mapped = nil
        order.hold(now: state.now)
      }
      if let mapped {
        #if SORTIE_CEILING
          if let rays {
            let clear = try rays.integrate(mapped)
            explorer.ceilingObservation(mapped, clear: clear, hits: rays.hits)
          } else { explorer.observe(mapped) }
        #else
          explorer.observe(mapped)
        #endif
        try direction?.trace?.observe(mapped, at: i, index: item.row.n, space: explorer.freeSpace())
      }
      if !planner.busy, tour == nil, mode == .phone, let telemetry = item.row.telemetry {
        let previous = order
        let start = DispatchTime.now().uptimeNanoseconds
        let asked = order.update(
          now: state.now, pose: latest, telemetry: telemetry, map: explorer.freeSpace(),
          budget: explorer.currentReturnBudget, postWish: postWish
        ) {
          explorer.wish(pose: latest, telemetry: telemetry, now: state.now)
        }
        #if SORTIE_GUIDED
          if asked, let guided {
            order.wish = guided.wish(pose: latest, telemetry: telemetry, now: state.now,
              space: explorer.freeSpace(), budget: order.budget, ordinary: order.wish)
          }
        #endif
        #if SORTIE_ROUTE
          order.route = asked ? explorer.homeRoute?.make(FlightGuardCore.HomeRoute.init) : nil
        #else
          _ = asked
        #endif
        if asked {
          try planner.answer(&order, previous: previous, start: start, tick: i, pose: latest, telemetry: telemetry)
        } else if planner.charging {
          order.hold(now: state.now)
        }
      }
    }
    if mode != .phone {
      let previous = order
      let start = DispatchTime.now().uptimeNanoseconds
      order.appAt = state.now
      order.wish = explorer.wish(pose: latest, telemetry: state.telemetry, now: state.now)
      order.space = explorer.freeSpace()
      order.budget = explorer.currentReturnBudget
      #if SORTIE_ROUTE
        order.route = explorer.homeRoute?.make(FlightGuardCore.HomeRoute.init)
      #endif
      try planner.answer(&order, previous: previous, start: start, tick: i, pose: latest, telemetry: state.telemetry)
    }
    let telemetry = ceiling?.fix == true
      ? idealMotion.replace(state.telemetry, at: state.truth) : state.telemetry
    let seconds = min(drone.profile.flightSeconds * (telemetry.batteryPercent ?? 100) / 100,
      drone.profile.flightSeconds - (state.now - (launch ?? state.now)))
    let available = seconds - max(15, drone.profile.flightSeconds * 0.2)
    if ceiling?.standIn == true, state.flight == .flying {
      if let tour {
        order.wish = tour.wish(state.truth, remaining: available)
        reserveReturn = tour.end == "battery return"
      } else {
        var lead = (state.truth.body.position - site.world.launch.position).norm / 0.8
        if case .seconds(let quoted) = order.budget { lead = max(lead, quoted) }
        if available <= lead { reserveReturn = true }
      }
    }
    let wish = doorWind?.request(i, state, launch: launch) ?? order.wish
    let map = rays == nil ? (order.space ?? explorer.freeSpace()) : explorer.freeSpace()
    if let mapped {
      direction?.history?.accepted(mapped, map: map)
    }
    let command: FlightGuardCore.OperatorCommand =
      scanReady && launch == nil && i >= 20 && latest.usableLock ? .takeOff : doorWind?.stop == true ? .stop : .none
    var input = GuardInputs(
      prior: guardCore, map: map, now: state.now, appAt: order.appAt, pose: latest,
      telemetry: telemetry, command: command, budget: order.budget,
      profile: drone.profile)
    #if SORTIE_ROUTE
      if let route = order.route, latest.usableLock, route.time == latest.time {
        input.homeRoute = route
        if result != nil, latest.time == arriving?.frame?.time {
          input.homeLegs = route.points.count
          input.routeStamp = route.time
        }
      }
    #endif
    #if SORTIE_GROUND
      // LandingCheck owns corroboration. Deliver only the view of this
      // exposure, never the previous tick's proof or an ideal render.
      if ceiling?.standIn != true, let frame = arriving?.frame, let launch, result != nil {
        if let submitted, let paired = arriving?.row.telemetry {
          ground?.learn(frame, depth: submitted, pose: latest, telemetry: paired, since: launch)
        }
        if seekingPad || wish.phase == .land || wish.phase == .done || wish.phase == .goHome
          || state.telemetry.flight == .landing
        {
          let assessment = ground?.observe(
            frame, pose: latest, now: state.now,
            telemetry: telemetry, profile: drone.profile, map: map, since: launch,
            depth: submitted)
          input.proofSince = assessment?.proofSince
          input.twiceSeen = assessment?.twiceSeen
          input.groundCheck = assessment?.status.rawValue
          input.visiblePad = assessment?.coverage?.polygon
          input.minimumHeight = assessment?.minimumHeight
          if let view = assessment?.view, view.time == frame.time,
            FlightSample.registered(latest, frame: frame), assessment?.twiceSeen == 64,
            assessment?.proofSince != nil
          {
            input.landingView = view
            input.viewTime = view.time
            let s = view.surface
            lastClear = (view.time, [s.centre.x, s.centre.z, s.halfWidth])
          }
        }
      }
      input.lastClearAge = lastClear.map { state.now - $0.time }
      input.lastClearSquare = lastClear?.square
    #endif
    person?.update(&input, wish: wish, state: state, applied: applied, launched: launch != nil)
    let decision: FlightGuardCore.Decision
    if ceiling?.standIn == true {
      decision = TrueGuard(world: site.world).decide(
        wish, at: state.truth, flight: state.flight, launch: command == .takeOff,
        depleted: available <= 0)
    } else {
      decision = input.apply(&guardCore, wish)
      proofs?.observe(guardCore)
    }
    #if SORTIE_PEOPLE
      if let occupants {
        // Only a published check counts. A generic obstruction, a landing
        // answer or simulator truth cannot stand in for person detection.
        let detected = Mirror(reflecting: decision).descendant("personDetected") as? Bool
        try occupants.tick(state, space: map, exposure: arriving?.exposure,
          depth: submitted, detected: detected)
      }
    #endif
    #if SORTIE_GROUND
      guard !decision.mapOnly else { throw DroneFailure.refused("Missing pad picture requirement") }
      input.mapOnly = decision.mapOnly
      input.carriedProof = decision.carriedProof
      seekingPad = decision.landing || decision.helpReason == .landingSiteUnverified
    #endif
    // Match ScanSim. Only the live decision can acknowledge this wish.
    // Guard replays below must never advance the explorer's brake state.
    #if !SORTIE_NO_FEEDBACK
      #if SORTIE_NO_WIND_READING
        let wind = drone.profile.wind
      #else
        let wind = guardCore.windAllowance
      #endif
      if tour == nil && (!planner.charging || planner.feedback != nil) {
        explorer.observeGuard(reserveReturn ? .battery : decision.reason,
          at: planner.feedback ?? state.now, windAllowance: wind)
      }
    #endif
    let refusal = ceiling?.standIn == true ? nil : try audit.inspect(
      input, wish: wish, decision: decision, delivered: result != nil || direction != nil,
      alternatives: direction == nil)
    if let direction {
      var station = tour?.index
      var returning = tour?.returning
      #if SORTIE_GUIDED
        if let guided {
          station = guided.index
          returning = guided.returning
        }
      #endif
      try direction.append(
        input, i: i, n: arriving?.row.n, state: state, wish: wish, decision: decision,
        refusal: refusal, explorer: explorer, ceiling: ceiling,
        tourIndex: station, tourReturning: returning,
        descent: ceiling?.standIn == true ? nil : LandingAudit(
          input, after: guardCore, decision: decision, shaftAge: refusal?.shaftAge,
          applied: applied),
        charge: ceiling?.standIn == true ? nil : DescentCharge(input, after: guardCore),
        paired: arriving?.row.telemetry,
        exposure: arriving?.exposure, estimate: ceiling?.fix == true && result != nil ? latest : result?.pose,
        pictureFlight: arriving?.row.flight, coarse: plan.coarse, close: plan.close,
        surface: surface?.coverage ?? 0)
      #if SORTIE_OPENINGS
        let landed = launch != nil && state.flight == .grounded
        if applied || landed {
          try owner?.update(
            i, input: input, frame: arriving?.frame, depth: submitted, decision: decision,
            landed: landed,
            explorer: explorer, core: &guardCore, controls: controls)
        }
      #endif
      return decision
    }
    try metre?.append(
      input, wish: wish, decision: decision, options: refusal?.options, truth: state.truth,
      n: arriving?.row.n,
      received: result == nil ? nil : arriving?.exposure)
    if var row = arriving?.row {
      row.refusal = refusal
      row.pitch = wish.gimbalPitch
      if let result {
        row.air = audit.air(latest, map)
        if let depth = result.depth {
          row.depth = DepthAudit(depth, submitted: submitted, map: map)
        }
      }
      row.phase = wish.phase.rawValue
      row.reason = String(describing: decision.reason)
      row.action = String(describing: decision.action)
      row.sticks = decision.sticks
      row.velocity = wish.velocity
      row.turn = wish.turn
      row.landing = decision.landing
      row.clearance = decision.reason == .blocked && tight(map, wish, state)
      if decision.reason == .blocked && launch == nil && row.fix?.lock == true {
        row.launchProbe = LaunchProbe(
          map: map, pose: latest,
          age: state.now - min(latest.time, state.telemetry.receivedAt), profile: drone.profile)
      }
      row.evaluated = state.now
      try write(row)
    }
    return decision
  }

  private func write(_ row: Picture) throws {
    var data = try encoder.encode(row)
    data.append(10)
    try FileHandle.standardOutput.write(contentsOf: data)
  }

  private func drive(on explorer: isolated DroneExplorer) async throws {
    let time = clock
    #if SORTIE_DOOR_WIND
      if let doorWind, doorWind.start {
        await drone.beginDoorWind(speed: doorWind.spec.speed / 100, rise: doorWind.spec.rise)
      }
    #endif
    switch action {
    case .takeOff:
      try await drone.takeOff()
      launch = time
    case .land:
      try await drone.land()
      guardCore.landAccepted(at: time)
    case .confirmLanding: try await drone.confirmLanding()
    case .forceLand: try await drone.forceLand()
    case .none: break
    }
    if let pitch { try await drone.setGimbal(pitch: pitch) }
    await drone.setSticks(sticks)
  }

  // Swift 6.2 can under-allocate a suspension frame containing SimulationState
  // and an inout update to Picture. Keep both on the heap across suspension.
  private var snapshot: Snapshot!

  @inline(never)
  private func record(_ result: Observation) {
    pending.last?.row.direct = Fix(result.pose, snapshot.state.truth, result.landmarks)
  }

  // Swift 6.2 sizes an async frame too small when a value in it is aligned to
  // more than 16 bytes (any SIMD3<Double>, so every pose, world, scan, mission).
  // Which frames come out short changes with the staged modules. So no async
  // function of the pilot holds such a value: they live in these fields or in
  // Stage and Prepared, and only synchronous steps touch them.
  private var mission: Mission!
  private var decided: FlightGuardCore.Decision!
  private var observed: Observation?
  private var last = ""

  @inline(never)
  private func direct(_ i: Int, on explorer: isolated DroneExplorer) async throws {
    let original = try capture(i)
    if direction == nil { record(await raw.observe(original)) }
  }

  @inline(never)
  private func look(_ i: Int, on explorer: isolated DroneExplorer) async {
    if let input = delivery(i) { observed = await main.observe(input) }
  }

  private var clock: Double { @inline(never) get { snapshot.state.now } }
  private var action: FlightGuardCore.Action { @inline(never) get { decided.action } }
  private var pitch: Double? { @inline(never) get { decided.gimbalPitch } }
  private var sticks: Sticks { @inline(never) get { decided.sticks } }

  private func adopt(on explorer: isolated DroneExplorer) async throws {
    try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  }

  @inline(never)
  private func equip(_ start: Prepared) throws {
    mission = try confirm()
    room = RoomCoverage(plan, site: site, mission: mission)
    if direction != nil, journey == nil, ["Home","Homes"].contains(site.lot.name),
      ProcessInfo.processInfo.environment["SORTIE_OWNER"] == nil,
      ProcessInfo.processInfo.environment["SORTIE_PEOPLE"] == nil
    {
      scoringMission = mission
    }
    if ceiling != nil {
      sealedCells = Ceiling.sealed(plan, world: site.world)
    }
    if ceiling == .tour, let surface {
      let route = Tour(site.world, mission: mission, plan: plan, surface: surface)
      history = try TourHistory(route, prior: ProcessInfo.processInfo.environment["SORTIE_TOUR_PREFIX"])
      tour = route
    }
    #if SORTIE_OPENINGS
      guard let script = ProcessInfo.processInfo.environment["SORTIE_OWNER"] else {
        throw DroneFailure.refused("Missing owner")
      }
      owner = try RoomOwner(
        script: script, mission: mission, spin: start.scan, lot: site.lot, profile: drone.profile,
        directory: directory, throughDoorways: site.world.space.throughDoorways)
    #endif
    #if SORTIE_GROUND
      // The staged Spin.swift multiplies each range by 1 + 0.012 * noise
      // with noise in [-1, 1]. No per-exposure truth enters the comparison.
      ground = LandingCheck(scan: start.scan.padSpin, hardRangeLimit: 0.012)
    #endif
  }

  @inline(never)
  private func lift(_ start: Prepared, on explorer: isolated DroneExplorer) throws {
    try explorer.begin(scan: start.scan, space: site.world.space, profile: drone.profile, resume: nil)
    try journey?.begin(mission, site: site, spin: start.scan, profile: drone.profile)
    #if SORTIE_PEOPLE
      try occupants?.phone(start.scan, world: site.world, space: explorer.freeSpace())
    #endif
    audit.begin(explorer.freeSpace())
    try direction?.trace?.begin(start.scan)
    if let direction, site.world.home < 8 {
      direction.history = try HoverHistory(start.scan, space: site.world.space)
    }
  }

  @inline(never)
  private func judge(_ i: Int) {
    if scoringMission != nil {
      motion.tick(snapshot.state.truth, scored: snapshot.state.flight == .flying && i % 5 == 0)
    }
    if direction != nil && snapshot.state.flight == .flying && i % 5 == 0 {
      if surface == nil { surface = Surface(site.unoccupied) }
      if scoringMission != nil { scored.append(snapshot.state.truth.camera) }
      history?.cameras.append(snapshot.state.truth.camera)
      plan.observe(snapshot.state.truth)
      room?.observe(snapshot.state.truth)
      surface?.observe(snapshot.state.truth)
    }
  }

  @inline(never)
  private func follow(_ i: Int, on explorer: isolated DroneExplorer) throws -> Bool {
    guard let updated = try journey?.update(
      i, now: snapshot.state.now, telemetry: snapshot.state.telemetry, pose: latest,
      landing: decided.landing, order: order, explorer: explorer,
      core: &guardCore, controls: controls)
    else { return false }
    mission = updated
    return true
  }

  #if SORTIE_OPENINGS
    @inline(never)
    private func ask() -> Bool {
      guard let changed = owner?.takeMission() else { return false }
      mission = changed
      return true
    }
  #endif

  @inline(never)
  private func step(_ i: Int, applied: Bool, on explorer: isolated DroneExplorer) throws {
    decided = try tick(i, result: observed, applied: applied, explorer: explorer)
    if applied { last = String(describing: decided.reason) }
  }

  private var aloft: Bool { @inline(never) get { snapshot.state.flight != .grounded } }

  private func run(
    _ start: Prepared, explorer: isolated DroneExplorer = DroneExplorer()
  ) async throws {
    try equip(start)
    if direction == nil { try await raw.begin(start, for: drone) }
    try await adopt(on: explorer)
    try lift(start, on: explorer)
    _ = await drone.connect()
    snapshot = await drone.stepSnapshot(0.25)
    var airborne = false
    let limit = ProcessInfo.processInfo.environment["SORTIE_SECONDS"].flatMap(Int.init) ?? 750
    guard (1...750).contains(limit) else { throw DroneFailure.refused("Observation length") }
    var truncated = false
    let worst = ["camera_ms", "radio_min", "radio_span", "decode_ms", "track_min", "track_span"]
      .map(Trial.int).reduce(0, +)
    for i in 0..<(limit * 20 + (worst + 49) / 50) {
      try direction?.checkpoint(i)
      judge(i)
      let finished = airborne && !aloft || launch == nil && i >= 200
      truncated = truncated || (!finished && i >= limit * 20)
      let done = finished || truncated
      if !done && i % (20 / Trial.int("video_hz")) == 0 {
        try await direct(i, on: explorer)
      }
      observed = nil
      await look(i, on: explorer)
      try step(i, applied: !done, on: explorer)
      if !done {
        try await drive(on: explorer)
        #if SORTIE_OPENINGS
          if ask() { try await adopt(on: explorer) }
        #endif
        if try follow(i, on: explorer) { try await adopt(on: explorer) }
      } else if pending.isEmpty {
        break
      }
      snapshot = await drone.stepSnapshot(0.05)
      airborne = airborne || aloft
    }
    try finish(airborne: airborne, last: last, truncated: truncated)
  }

  @inline(never)
  private func finish(airborne: Bool, last: String, truncated: Bool) throws {
    let state = snapshot.state
    try codec.finish()
    try planner.save(directory)
    var outcome = Outcome(
      seed: site.world.seed, launch: launch, time: state.now,
      landed: airborne && state.flight == .grounded, contact: state.contact,
      remaining: state.telemetry.batteryPercent, coarse: plan.coarse, close: plan.close,
      landingError: (state.truth.body.position - site.world.launch.position).norm,
      surface: surface?.coverage, room: room?.score, last: last, truncated: truncated,
      delivery: mode.rawValue)
    outcome.upperLimit = proofs
    outcome.doorWind = doorWind?.spec
    outcome.triggered = doorWind?.triggered
    outcome.air = snapshot.air
    if let scoringMission {
      let folder = URL(fileURLWithPath: directory, isDirectory: true)
      let cache = ProcessInfo.processInfo.environment["SORTIE_MASK_CACHE"].map { URL(fileURLWithPath: $0) }
      let mask = try ReachScore(site.unoccupied, mission: scoringMission, beside: folder, shared: cache)
      guard motion.samples.count == scored.count else { throw DroneFailure.refused("Missing motion") }
      let blur = PairBlur(motion.samples)
      outcome.reachable = mask.score(scored, ceiling: ceiling?.label, blur: blur)
      outcome.blur = blur.report
      try encoder.encode(motion.samples).write(to: URL(fileURLWithPath: directory + "/score-motion.json"))
      try encoder.encode(scored).write(to: URL(fileURLWithPath: directory + "/score-poses.json"))
    }
    #if SORTIE_GUIDED
      if let guided {
        outcome.tourRoute = site.fixtureRoute?.record.mode
        outcome.tourViews = guided.stops.count
        outcome.tourVisited = guided.index - guided.skipped
        outcome.tourSkipped = guided.skipped
      }
    #endif
    if let ceiling {
      outcome.ceiling = ceiling.label
      outcome.shots = shots
      outcome.cameraPixels = rays?.pixels
      outcome.tourViews = tour?.views.count
      outcome.horizontalViews = tour?.horizontal
      outcome.tourSkipped = tour?.skipped
      outcome.sealedCells = sealedCells
      outcome.tourVisited = tour?.index
      outcome.tourEnd = tour?.returning == true ? tour?.end : nil
      outcome.reserveReturn = reserveReturn
      if let tour, var record = history, airborne {
        record.next = tour.index
        record.batteries += 1
        outcome.union = record.score(site.world)
        try encoder.encode(record).write(to: URL(fileURLWithPath: directory + "/tour.json"))
      }
    }
    if let person {
      try encoder.encode(person.events).write(to: URL(fileURLWithPath: directory + "/landing.json"))
    }
    #if SORTIE_PEOPLE
      if let occupants, let people = state.truth.world.people {
        try encoder.encode(occupants.report(people)).write(
          to: URL(fileURLWithPath: directory + "/people.json"))
      }
    #endif
    try encoder.encode(outcome).write(to: URL(fileURLWithPath: directory + "/outcome.json"))
  }
}
