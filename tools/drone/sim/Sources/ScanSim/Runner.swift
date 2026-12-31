import DroneExplore
import DroneKit
import DroneSimulated
import Foundation

struct Result: Codable {
  var tracker: String
  var planner: String
  var pictures = 0, visual = 0, coarseFixes = 0
  let home: Int, seed: UInt64, fault: String
  let contact: Bool, minimumClearance: Double, coverage: Double, reachableM2: Double
  let landed: Bool, duration: Double, landingError: Double
  let coarse, close, planM2, facesAtFiveMetres: Double
  let meanStepMS, p95StepMS, maxStepMS: Double
  let peakRSSKiB: Int
  let blockedTicks: Int
  let invisibleWireMetres, maxDistance, maxGPSError: Double
  let entered: Bool
  let launch: P
  let battery: Int
  var motion = MotionCounts()
  let breakdown: Breakdown
}

struct Scene: Codable {
  var tracker: String?
  var planner: String?
  var boxes: [[P]]
  var seed: UInt64
  var cameras: [Pose] = []
  var coverage: [Double] = []
  var marks: [SIMD3<Float>]?
}

struct NoiseModel {
  var seed: UInt64
  mutating func random() -> Double {
    seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
    return Double(seed >> 11) / 4_503_599_627_370_496 - 1
  }
  mutating func view(_ exposure: Exposure, estimate: Pose) -> DepthView {
    var d = exposure.world.depth(
      camera: exposure.camera, width: 48, height: 27, time: exposure.time)
    d.camera = estimate
    d.relativeError = 0.025
    d.texture = exposure.glare ? 0.08 : 0.75
    var ranges = [Float](repeating: 0, count: d.metres.count)
    for i in d.metres.indices {
      if random() < (exposure.glare ? 0.2 : -0.8) {
        d.metres[i] = 0
      } else if d.metres[i] > 5 {
        // A far, resolved surface supplies a lower bound, never a sky ray.
        if d.metres[i] < 25 { ranges[i] = min(6, d.metres[i]) * 0.9 }
        d.metres[i] = 0
      } else {
        d.metres[i] *= Float(1 + 0.025 * (random() + random() + random()))
      }
    }
    d.clearRanges = .init(metres: ranges, confidence: .init(repeating: 0.9, count: ranges.count))
    return d
  }
}

struct Campaign {
  var surface: Surface
  var plan: Footprint
  var checkpoint: Data?
  var battery = 0
  let launches: [P]

  init(world: SimulatedWorld, launches: [P]) {
    surface = Surface(world)
    plan = Footprint(world)
    self.launches = launches
  }
}

/// Keep observation, planning and guarding on one actor turn. In particular,
/// SIMD poses and the map snapshot never span a Swift 6.2 async suspension.
private final class Pilot {
  let world: SimulatedWorld
  let profile: DroneProfile
  let wide, trace, record: Bool
  let configuration: Configuration
  var tracker: any SimTracking
  let camera: CameraControl?
  var guardCore: FlightGuardCore
  var stereo = Stereo()
  var noise: NoiseModel
  var scene: Scene
  var breakdown = Breakdown()
  var motion = MotionCounter()
  var timings = [Double]()
  var blocked = 0
  var lastPhase = FlightWish.Phase.hover
  var launched = false
  var sampledVideo: Exposure?
  var sample = PoseEstimate(time: 0, state: .searching)

  let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)

  init(
    world: SimulatedWorld, profile: DroneProfile, configuration: Configuration,
    camera: CameraControl?, trace: Bool,
    record: Bool
  ) {
    self.world = world
    self.profile = profile
    self.configuration = configuration
    self.camera = camera
    if let camera {
      tracker = camera
    } else {
      tracker = ModelTracker(world: world, model: configuration.model)
    }
    self.trace = trace
    self.record = record
    wide = (world.space.outline[2] - world.space.outline[0]).max() > 20
    guardCore = FlightGuardCore(profile: profile, controls: controls)
    noise = NoiseModel(seed: world.seed)
    scene = Scene(
      tracker: configuration.id, planner: configuration.planner,
      boxes: world.boxes.map { [$0.low, $0.high] }, seed: world.seed)
  }

  func confirm(launches: [P]) throws -> Mission {
    let proposal = AreaProposal(
      id: "site", name: "Site", source: .walked, outline: world.space.outline, error: 0.08)
    let area = Area(proposal)
    let avoid = world.boxes.filter { $0.finish == .wire }.compactMap { box in
      let a = box.low.x - 2
      let b = box.high.x + 2
      let c = box.low.z - 2
      let d = box.high.z + 2
      let strip = AreaProposal(
        id: "wire", name: "Wire", source: .drawn,
        outline: [.init(a, c), .init(b, c), .init(b, d), .init(a, d)], error: 0.2)
      return Area(strip)
    }
    let draft = Mission(
      scan: [area], mayFly: [area], avoid: avoid, launches: launches,
      detail: wide ? .overview : .standard, heightLimit: world.space.ceiling)
    guard let shown = guardCore.previewMission(draft, at: 0),
      let mission = guardCore.confirmByPersonPress(shown, current: draft, using: controls, at: 0.1)
    else { throw DroneFailure.refused("Invalid site") }
    return mission
  }

  func start(_ explorer: isolated DroneExplorer, checkpoint: Data?) throws {
    // In the direct arm both consumers must see the same handheld scan.
    // Synthetic stereo pairs belong only to the fitted simulation.
    var scan =
      camera == nil ? world.spinScan(rgb: false, extended: true) : CameraControl.scan(world)
    if camera == nil { stereo.sweep(world, scan: &scan) }
    breakdown.spin = Double(scan.keyframes.count) * 0.5
    try explorer.begin(scan: scan, space: world.space, profile: profile, resume: checkpoint)
  }

  func step(
    explorer: isolated DroneExplorer, tick: Int, state: SimulationState, campaign: inout Campaign
  ) -> FlightGuardCore.Decision {
    let begin = ProcessInfo.processInfo.systemUptime
    // The paired experiment tracks at 10 Hz, while the guard and
    // telemetry run at 20 Hz. Reuse the matching image along with the fix.
    if tick.isMultiple(of: 2) {
      sample = tracker.estimate(state)
      sampledVideo = camera == nil ? state.video : camera?.exposure
    }
    let pose = sample
    let video = sampledVideo
    let precise = pose.canCapture(at: state.now)
    let integrate =
      tick % 5 == 0 && (state.flight == .flying || state.flight == .landing)
      && pose.time >= state.now - 0.3 && precise
    if integrate, let video {
      campaign.surface.observe(video)
      campaign.plan.observe(video)
    }
    if tick % 14 == 0, record {
      scene.cameras.append(state.truth.camera)
      scene.coverage.append(wide ? campaign.plan.coarse : campaign.surface.coverage)
    }
    if let camera {
      if let d = camera.depth {
        if precise { explorer.observe(d) }
        camera.depth = nil
      }
    } else if integrate, let video, let camera = pose.camera {
      // The map uses the pose at exposure. The guard adds motion age separately.
      let bound = pose.positionBound(age: 0)
      // The same transverse pair as on a survey flight can resolve the pad.
      // Only use matched camera depth. No launch mesh grants a fresh shaft.
      let inspecting =
        (camera.position - world.launch.position).norm < 2.4
        && camera.rotate(P(0, 0, -1)).y < -0.94 && breakdown.returning
      if wide || inspecting {
        var d = stereo.sample(
          video.world, truth: video.camera, estimate: camera, bound: bound, time: video.time,
          glare: video.glare)
        d.texture = video.texture
        explorer.observe(d)
      } else {
        var d = noise.view(video, estimate: camera)
        d.positionBound = bound
        explorer.observe(d)
      }
    }
    let planning = ProcessInfo.processInfo.systemUptime
    let wish = explorer.wish(pose: pose, telemetry: state.telemetry, now: state.now)
    breakdown.planningMS += 1000 * (ProcessInfo.processInfo.systemUptime - planning)
    if state.flight == .flying {
      motion.record(
        wish, goal: explorer.goalPosition, seekingLock: explorer.seekingLock,
        at: state.truth.body.position, dt: 0.05)
    }
    let map = explorer.freeSpace()
    let decision = guardCore.step(
      now: state.now, wish: wish, pose: pose, telemetry: state.telemetry,
      pictureAt: video?.time ?? -.infinity, space: map, appAt: state.now,
      command: !launched && tick >= 20 && precise ? .takeOff : .none,
      returnBudget: explorer.currentReturnBudget)
    explorer.observeGuard(decision.reason, at: state.now, windAllowance: guardCore.windAllowance)
    if decision.action == .takeOff { launched = true }
    timings.append((ProcessInfo.processInfo.systemUptime - begin) * 1000)
    breakdown.land(state: state, pose: pose, decision: decision, profile: profile, map: map)
    breakdown.count(
      state: state, pose: pose, wish: wish, decision: decision, profile: profile,
      planner: explorer.speedRule)
    if decision.reason == .blocked { blocked += 1 }
    if trace, decision.action == .takeOff || tick == 200 {
      let bound = pose.sweepBound(
        age: state.now - min(pose.time, state.telemetry.receivedAt), speed: 0, braking: 1.2,
        wind: profile.wind)
      let h = P(0.278, 0.14, 0.278) + bound
      print(
        "Launch", decision.reason, "fix", pose.body?.position as Any, "sigma", pose.error,
        "age", state.now - pose.time, "box", h,
        map.freeTravel(from: world.launch.position, along: P(0, 1, 0), halfExtents: h, limit: 1.32),
        map.freeTravel(
          from: world.launch.position, along: P(0, 1, 0), halfExtents: P(0.318, 0.18, 0.318),
          limit: 1.32))
    }
    if trace && (tick % 100 == 0 || lastPhase != wish.phase || decision.action != .none) {
      print(
        configuration.id, configuration.planner, Int(state.now), wish.phase, decision.reason,
        decision.action,
        state.truth.body.position,
        Int((wide ? campaign.plan.coarse : campaign.surface.coverage) * 100), wish.velocity,
        decision.sticks)
      if wide, let p = pose.body?.position {
        let dirs = [P(-1, 0, 0), P(1, 0, 0), P(0, 0, -1), P(0, 0, 1), P(0, 1, 0), P(0, -1, 0)]
        let h =
          P(0.278, 0.14, 0.278)
          + pose.sweepBound(
            age: state.now - pose.time, speed: 0.1, braking: 1.2, wind: profile.wind)
        print(
          "Air", h, dirs.map { map.freeTravel(from: p, along: $0, halfExtents: h, limit: 4) },
          "shaft", map.landingShaft(at: p, halfExtents: P(repeating: h.x)))
      }
    }
    lastPhase = wish.phase
    return decision
  }

  var maxDistance = 0.0
  var maxGPSError = 0.0
  var entered = false

  // Keep SIMD temporaries in synchronous functions even in optimized
  // builds. Swift 6.2 can underallocate aligned async frame spills.
  @inline(never)
  func ready(
    _ fault: SimulationFault?, injected: Bool, state: SimulationState,
    explorer: isolated DroneExplorer
  ) -> Bool {
    let pos = state.truth.body.position
    let distance = (pos - world.launch.position).norm
    maxDistance = max(maxDistance, distance)
    maxGPSError = max(maxGPSError, (pos - state.gps.position).norm)
    if let door = world.doorway, pos.z < door.z - 0.8 { entered = true }
    let ready =
      switch fault {
      case .doorBehind: entered
      case .distantBattery: distance > 3.5
      case .vehicle: state.flight == .landing && pos.y > 1
      default: state.now >= 40
      }
    if let fault, !injected, ready, state.flight == .flying || state.flight == .landing {
      if fault == .tileFailure { explorer.simulatePageLoss(at: pos) }
      return true
    }
    return false
  }

  @inline(never)
  func finish(
    _ explorer: isolated DroneExplorer, state: SimulationState, campaign: inout Campaign,
    airborne: Bool, fault: SimulationFault?, injected: Bool, output: URL?, saving: Bool
  ) throws -> Result {
    if let output {
      scene.marks = campaign.plan.marks
      campaign.plan.marks = nil
      scene.cameras.append(state.truth.camera)
      scene.coverage.append(wide ? campaign.plan.coarse : campaign.surface.coverage)
      try JSONEncoder().encode(scene).write(to: output, options: .atomic)
    }
    if trace {
      var missing = [String: Double]()
      for patch in campaign.surface.remaining {
        let n = patch.normal
        let label =
          n.y > 0 ? (patch.centre.y < 0.01 ? "ground" : "top") : n.y < 0 ? "bottom" : "side"
        missing[label, default: 0] += patch.area
      }
      print("Missed m²", missing)
    }
    if saving && airborne && state.flight == .grounded && !state.contact {
      campaign.checkpoint = try explorer.saved()
    }
    let timings = self.timings.sorted()
    var usage = rusage()
    #if os(Linux)
      getrusage(Int32(RUSAGE_SELF.rawValue), &usage)
      let memory = usage.ru_maxrss
    #else
      getrusage(RUSAGE_SELF, &usage)
      let memory = usage.ru_maxrss / 1024
    #endif
    if let flying = breakdown.flyingSeconds, flying > 0 {
      breakdown.viewsPerMinute = Double(explorer.viewpoints) * 60 / flying
    }
    breakdown.settlingSeconds = explorer.settlingSeconds
    breakdown.airHoverSeconds = explorer.airHoverSeconds
    breakdown.padTimeouts = explorer.padTimeouts
    breakdown.awaitingGuardLanding = explorer.awaitingGuardLanding
    return Result(
      tracker: configuration.id, planner: configuration.planner, pictures: tracker.pictures,
      visual: tracker.visual, coarseFixes: tracker.coarse,
      home: world.home, seed: world.seed, fault: fault?.rawValue ?? "none",
      contact: state.contact, minimumClearance: airborne ? state.minimumClearance : 0,
      coverage: wide ? campaign.plan.coarse : campaign.surface.coverage,
      reachableM2: wide ? campaign.plan.area : campaign.surface.area,
      landed: airborne && state.flight == .grounded && (fault == nil || injected),
      duration: state.now, landingError: (world.launch.position - state.truth.body.position).norm,
      coarse: campaign.plan.coarse, close: campaign.plan.close, planM2: campaign.plan.area,
      facesAtFiveMetres: campaign.surface.coverage,
      meanStepMS: timings.reduce(0, +) / Double(timings.count),
      p95StepMS: timings[timings.count * 95 / 100],
      maxStepMS: timings.last!, peakRSSKiB: memory, blockedTicks: blocked,
      invisibleWireMetres: campaign.surface.wires, maxDistance: maxDistance,
      maxGPSError: maxGPSError, entered: entered, launch: world.launch.position,
      battery: campaign.battery, motion: motion.counts, breakdown: breakdown)
  }

}

func run(
  _ world: SimulatedWorld, fault: SimulationFault?, output: URL?, trace: Bool,
  campaign: inout Campaign, saving: Bool = false, configuration: Configuration,
  real: (any DroneTracking)? = nil, explorer: isolated DroneExplorer
) async throws
  -> Result
{
  let drone = SimulatedDrone(world: world)
  guard configuration.direct == (real != nil) else {
    throw DroneFailure.refused("Tracker mismatch")
  }
  let camera = real.map { CameraControl($0, seed: world.seed) }
  if let real { try await real.begin(scan: CameraControl.scan(world), profile: drone.profile) }
  let pilot = Pilot(
    world: world, profile: drone.profile, configuration: configuration, camera: camera,
    trace: trace, record: output != nil)
  let wide = pilot.wide
  if wide && output != nil { campaign.plan.marks = [] }
  campaign.battery += 1
  let mission = try pilot.confirm(launches: campaign.launches)
  try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  try pilot.start(explorer, checkpoint: campaign.checkpoint)
  _ = await drone.connect()
  var state = await drone.advance(by: 0.25)
  var airborne = false
  var injected = false
  for tick in 0..<15_000 {
    if pilot.ready(fault, injected: injected, state: state, explorer: explorer), let fault {
      await drone.inject(fault)
      injected = true
      state = await drone.state()
    }
    camera?.remember(state.telemetry)
    if let camera, tick.isMultiple(of: 2), let frame = camera.frame(state) {
      camera.receive(await camera.tracker.track(frame, telemetry: camera.telemetry))
      camera.depth = await camera.tracker.takeDepth()
    }
    let decision = pilot.step(
      explorer: explorer, tick: tick, state: state, campaign: &campaign)
    if state.connected {
      switch decision.action {
      case .takeOff: try await drone.takeOff()
      case .land:
        try await drone.land()
        pilot.guardCore.landAccepted(at: state.now)
      case .confirmLanding: try await drone.confirmLanding()
      case .forceLand: try await drone.forceLand()
      case .none: break
      }
      if let pitch = decision.gimbalPitch { try await drone.setGimbal(pitch: pitch) }
      await drone.setSticks(decision.sticks)
    }
    state = await drone.advance()
    if state.flight != .grounded { airborne = true }
    if state.flight == .grounded && (airborne || tick >= 200) { break }
  }
  return try pilot.finish(
    explorer, state: state, campaign: &campaign, airborne: airborne,
    fault: fault, injected: injected, output: output, saving: saving)
}

struct Configuration: Sendable {
  let model: LossModel
  let id: String
  let baseline: Bool
  var planner: String { baseline ? "baseline" : "landmarks" }
  var direct: Bool { id == "DroneTracker raw" }
  init(directBaseline: Bool) {
    model = LossModel()
    id = "DroneTracker raw"
    baseline = directBaseline
  }
  init(_ args: [String]) throws {
    guard let i = args.firstIndex(of: "--model"), i + 1 < args.count else {
      throw DroneFailure.refused("Provide --model FILE")
    }
    let data = try Data(contentsOf: URL(fileURLWithPath: args[i + 1]))
    model = try JSONDecoder().decode(LossModel.self, from: data)
    guard model.valid, model.validated || args.contains("--diagnostic") else {
      throw DroneFailure.refused("Model failed held-out validation")
    }
    let digest = data.reduce(UInt64(14_695_981_039_346_656_037)) {
      ($0 ^ UInt64($1)) &* 1_099_511_628_211
    }
    id = (model.validated ? "fit " : "provisional ") + String(digest, radix: 16)
    baseline = args.contains("--baseline")
  }
}

@main struct ScanSim {
  static func world(_ id: Int, seed: UInt64) -> SimulatedWorld {
    if let site = SimulatedWorld.Site(rawValue: id) {
      return SimulatedWorld(site: site, seed: seed)
    }
    return SimulatedWorld(home: id, seed: seed)
  }
  /// Places offered by the simulated person. Only the launch positions
  /// are in the confirmed mission. The planner never receives the boxes.
  static func stages(_ world: SimulatedWorld, batteries: Int) throws -> [SimulatedWorld] {
    guard batteries > 1 else { return [world] }
    if let opening = world.doorway {
      let spot = opening - P(0, 0, 1.4)
      let approach = opening + P(0, 0, 0.5)
      guard
        !world.boxes.dropFirst().contains(where: {
          $0.intersects(from: approach, to: spot, halfExtents: P(repeating: 0.35))
        })
      else { return [world] }
      return [world, try world.launching(at: .init(spot.x, spot.z))]
    }
    guard world.space.outline[2].x > 25, world.space.outline[2].y > 17 else { return [world] }
    let sites: [SIMD2<Double>] = [
      .init(0, 16), .init(0, -16), .init(-12, 0), .init(12, 0), .init(-24, 0), .init(24, 0),
    ]
    return try [world] + sites.prefix(batteries - 1).map { try world.launching(at: $0) }
  }

  static func main() async {
    do { try await execute() } catch {
      FileHandle.standardError.write(Data("ScanSim failed — \(error)\n".utf8))
      exit(2)
    }
  }

  static func execute() async throws {
    let args = CommandLine.arguments
    if args.dropFirst().first == "--fit" {
      guard (4...6).contains(args.count) else { exit(64) }
      if try !Fit.run(
        root: URL(fileURLWithPath: args[2]), output: URL(fileURLWithPath: args[3]),
        manifest: args.count >= 5 ? URL(fileURLWithPath: args[4]) : nil,
        linkedRoot: args.count == 6 ? URL(fileURLWithPath: args[5]) : nil)
      {
        exit(1)
      }
      return
    }
    if args.dropFirst().first == "--summary" {
      if try !Summary.run(args) { exit(1) }
      return
    }
    guard args.count >= 3 else {
      print("ScanSim OUT COUNT [START] --model FILE [--baseline] [--trace] [--faults]")
      return
    }
    let dir = URL(fileURLWithPath: args[1], isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    if args[2] == "--replay", args.count == 4, let home = Int(args[3]), (0..<12).contains(home) {
      let scene = try JSONDecoder().decode(
        Scene.self, from: Data(contentsOf: dir.appendingPathComponent("run-\(home).json")))
      let world = world(home, seed: scene.seed)
      for pose in scene.cameras {
        let picture = world.render(camera: pose, width: 480, height: 270).picture
        guard let rgb = picture.rgb, rgb.count == 480 * 270 * 3 else {
          throw DroneFailure.refused("Replay")
        }
        try FileHandle.standardOutput.write(contentsOf: Data(rgb))
      }
      return
    }
    let config = try Configuration(args)
    let count = Int(args[2]) ?? 0
    let start = args.count > 3 ? Int(args[3]) ?? 0 : 0
    guard (0...1000).contains(count), (0...100000).contains(start) else { return }
    var results = [Result]()
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    func record(_ r: Result) throws {
      results.append(r)
      try encoder.encode(results).write(
        to: dir.appendingPathComponent("results-\(start).json"), options: .atomic)
      print(r)
    }
    let batteries =
      args.firstIndex(of: "--batteries").flatMap {
        $0 + 1 < args.count ? Int(args[$0 + 1]) : nil
      } ?? 1
    guard (1...64).contains(batteries) else { return }
    for i in start..<(start + count) {
      let id = Summary.world(outdoor: args.contains("--mixed"), seed: i + 1)
      let world = world(id, seed: UInt64(i + 1))
      let output =
        i < (args.contains("--mixed") ? 4 : 8) ? dir.appendingPathComponent("run-\(id).json") : nil
      let stages = try stages(world, batteries: batteries)
      var plan = Campaign(world: world, launches: stages.map { $0.launch.position })
      for j in 0..<batteries {
        let result = try await run(
          stages[j % stages.count], fault: nil, output: j == 0 ? output : nil,
          trace: args.contains("--trace"), campaign: &plan, saving: j + 1 < batteries,
          configuration: config, explorer: DroneExplorer(trackerAware: !config.baseline))
        try record(result)
        if result.contact || !result.landed { break }
      }
    }
    if args.contains("--faults") {
      for (i, f) in SimulationFault.allCases.enumerated() {
        let id =
          switch f {
          case .closedDoor, .doorBehind, .distantBattery: 1
          case .gust, .gpsJump: 11
          case .vehicle, .tileFailure: 0
          default: i
          }
        let world = world(id, seed: UInt64(1001 + i))
        var plan = Campaign(world: world, launches: [world.launch.position])
        try record(
          await run(
            world, fault: f, output: nil, trace: args.contains("--trace"), campaign: &plan,
            configuration: config, explorer: DroneExplorer(trackerAware: !config.baseline)))
      }
    }
  }
}
