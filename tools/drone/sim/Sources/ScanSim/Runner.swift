import DroneExplore
import DroneKit
import DroneSimulated
import Foundation

struct Result: Codable {
  let home: Int, seed: UInt64, fault: String
  let contact: Bool, minimumClearance: Double, coverage: Double, reachableM2: Double
  let landed: Bool, duration: Double, landingError: Double
  let meanStepMS, p95StepMS, maxStepMS: Double
  let peakRSSKiB: Int
  let blockedTicks: Int
  let invisibleWireMetres, maxDistance, maxGPSError: Double
  let entered: Bool
}

struct Scene: Codable {
  var boxes: [[P]]
  var seed: UInt64
  var cameras: [Pose] = []
  var coverage: [Double] = []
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

func run(_ world: SimulatedWorld, fault: SimulationFault?, output: URL?, trace: Bool) async throws
  -> Result
{
  let drone = SimulatedDrone(world: world)
  let explorer = DroneExplorer()
  let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  var guardCore = FlightGuardCore(profile: drone.profile, controls: controls)
  var noise = NoiseModel(seed: world.seed)
  var surface = Surface(world)
  var scene = Scene(boxes: world.boxes.map { [$0.low, $0.high] }, seed: world.seed)
  do {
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
      scan: [area], mayFly: [area], avoid: avoid, launches: [world.launch.position],
      heightLimit: world.space.ceiling)
    guard let shown = guardCore.previewMission(draft, at: 0),
      let mission = guardCore.confirmByPersonPress(shown, current: draft, using: controls, at: 0.1)
    else { throw DroneFailure.refused("Invalid site") }
    try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  }
  try await explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space, profile: drone.profile,
    resume: nil)
  _ = await drone.connect()
  var state = await drone.advance(by: 0.25)
  var timings = [Double]()
  var blocked = 0
  var airborne = false
  var injected = false
  var lastPhase = FlightWish.Phase.hover
  var maxDistance = 0.0
  var maxGPSError = 0.0
  var entered = false
  for tick in 0..<15_000 {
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
      if fault == .tileFailure { await explorer.simulatePageLoss(at: pos) }
      await drone.inject(fault)
      injected = true
      state = await drone.state()
    }
    let pose = state.estimate()
    let video = state.video
    let integrate =
      tick % 5 == 0 && (state.flight == .flying || state.flight == .landing)
      && pose.time >= state.now - 0.3
    if integrate, let video { surface.observe(video) }
    if tick % 14 == 0, output != nil {
      scene.cameras.append(state.truth.camera)
      scene.coverage.append(surface.coverage)
    }
    let begin = ProcessInfo.processInfo.systemUptime
    if integrate, let video, let camera = pose.camera {
      await explorer.observe(noise.view(video, estimate: camera))
    }
    let wish = await explorer.wish(pose: pose, telemetry: state.telemetry, now: state.now)
    let map = await explorer.freeSpace()
    let decision = guardCore.step(
      now: state.now, wish: wish, pose: pose, telemetry: state.telemetry,
      pictureAt: video?.time ?? -.infinity, space: map, appAt: state.now,
      command: tick == 8 ? .takeOff : (.none),
      returnBudget: await explorer.returnBudget())
    timings.append((ProcessInfo.processInfo.systemUptime - begin) * 1000)
    if decision.reason == .blocked { blocked += 1 }
    if trace, tick == 8 {
      print("Launch",decision.reason,map.freeTravel(from: world.launch.position,along: P(0,1,0),halfExtents: P(0.318,0.18,0.318),limit: 1.32))
    }
    if trace && (tick % 100 == 0 || lastPhase != wish.phase || decision.action != .none) {
      print(
        Int(state.now), wish.phase, decision.reason, decision.action,
        state.truth.body.position, Int(surface.coverage * 100), await explorer.progress())
    }
    lastPhase = wish.phase
    if state.connected {
      switch decision.action {
      case .takeOff: try await drone.takeOff()
      case .land:
        try await drone.land()
        guardCore.landAccepted(at: state.now)
      case .confirmLanding: try await drone.confirmLanding()
      case .forceLand: try await drone.forceLand()
      case .none: break
      }
      if let pitch = decision.gimbalPitch { try await drone.setGimbal(pitch: pitch) }
      await drone.setSticks(decision.sticks)
    }
    state = await drone.advance()
    if state.flight != .grounded { airborne = true }
    if state.flight == .grounded && (airborne || tick > 8) { break }
  }
  if let output { try JSONEncoder().encode(scene).write(to: output, options: .atomic) }
  if trace {
    var missing = [String: Double]()
    for patch in surface.remaining {
      let n = patch.normal
      let label = n.y > 0 ? (patch.centre.y < 0.01 ? "ground" : "top") : n.y < 0 ? "bottom" : "side"
      missing[label, default: 0] += patch.area
    }
    print("Missed m²", missing)
  }
  timings.sort()
  var usage = rusage()
  #if os(Linux)
    getrusage(Int32(RUSAGE_SELF.rawValue), &usage)
    let memory = usage.ru_maxrss
  #else
    getrusage(RUSAGE_SELF, &usage)
    let memory = usage.ru_maxrss / 1024
  #endif
  return Result(
    home: world.home, seed: world.seed, fault: fault?.rawValue ?? "none",
    contact: state.contact, minimumClearance: airborne ? state.minimumClearance : 0,
    coverage: surface.coverage, reachableM2: surface.area,
    landed: airborne && state.flight == .grounded && (fault == nil || injected),
    duration: state.now, landingError: (world.launch.position - state.truth.body.position).norm,
    meanStepMS: timings.reduce(0, +) / Double(timings.count),
    p95StepMS: timings[timings.count * 95 / 100],
    maxStepMS: timings.last!, peakRSSKiB: memory, blockedTicks: blocked,
    invisibleWireMetres: surface.wires, maxDistance: maxDistance,
    maxGPSError: maxGPSError, entered: entered)
}

@main struct ScanSim {
  static func world(_ id: Int, seed: UInt64) -> SimulatedWorld {
    if let site = SimulatedWorld.Site(rawValue: id) {
      return SimulatedWorld(site: site, seed: seed)
    }
    return SimulatedWorld(home: id, seed: seed)
  }
  static func main() async throws {
    let args = CommandLine.arguments
    guard args.count >= 3 else {
      print("ScanSim OUT COUNT [START] [--trace] [--faults]")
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
    for i in start..<(start + count) {
      let id = args.contains("--mixed") ? [8, 9, 10, 11][i % 4] : i % 8
      let world = world(id, seed: UInt64(i + 1))
      let output = i < 8 ? dir.appendingPathComponent("run-\(id).json") : nil
      try record(await run(world, fault: nil, output: output, trace: args.contains("--trace")))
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
        try record(await run(world, fault: f, output: nil, trace: args.contains("--trace")))
      }
    }
  }
}
