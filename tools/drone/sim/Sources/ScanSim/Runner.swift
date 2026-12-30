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
}

struct Scene: Codable {
  var boxes: [[P]]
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
    for i in d.metres.indices {
      if random() < -0.80 || d.metres[i] > 5 {
        d.metres[i] = 0
      } else {
        d.metres[i] *= Float(1 + 0.025 * (random() + random() + random()))
      }
    }
    return d
  }
}

func run(_ world: SimulatedWorld, fault: SimulationFault?, output: URL?, trace: Bool) async throws
  -> Result
{
  let drone = SimulatedDrone(world: world)
  let explorer = DroneExplorer()
  var guardCore = FlightGuardCore(profile: drone.profile)
  var noise = NoiseModel(seed: world.seed)
  var surface = Surface(world)
  var scene = Scene(boxes: world.boxes.map { [$0.low, $0.high] })
  try await explorer.begin(
    scan: world.spinScan(rgb: false), space: world.space, profile: drone.profile, resume: nil)
  _ = await drone.connect()
  var state = await drone.advance(by: 0.25)
  var timings = [Double]()
  var blocked = 0
  var airborne = false
  var injected = false
  var lastPhase = FlightWish.Phase.hover
  for tick in 0..<15_000 {
    if let fault, !injected, state.flight == .flying, state.now >= 40 {
      await drone.inject(fault)
      injected = true
      state = await drone.state()
    }
    let pose = state.estimate()
    let video = state.video
    let integrate = tick % 5 == 0 && state.flight == .flying && pose.time >= state.now - 0.3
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
      command: tick == 0 ? .takeOff : (fault == .ignoredLand && injected ? .land : .none),
      returnSeconds: await explorer.returnSeconds)
    timings.append((ProcessInfo.processInfo.systemUptime - begin) * 1000)
    if decision.reason == .blocked { blocked += 1 }
    if trace && (tick % 200 == 0 || lastPhase != wish.phase || decision.action != .none) {
      print(
        Int(state.now), wish.phase, decision.reason, decision.action,
        state.truth.body.position, Int(surface.coverage * 100), await explorer.progress())
    }
    lastPhase = wish.phase
    if state.connected {
      switch decision.action {
      case .takeOff: try await drone.takeOff()
      case .land: try await drone.land()
      case .forceLand: try await drone.forceLand()
      case .none: break
      }
      if let pitch = decision.gimbalPitch { try await drone.setGimbal(pitch: pitch) }
      await drone.setSticks(decision.sticks)
    }
    state = await drone.advance()
    if state.flight != .grounded { airborne = true }
    if state.flight == .grounded { break }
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
    maxStepMS: timings.last!, peakRSSKiB: memory, blockedTicks: blocked)
}

@main struct ScanSim {
  static func main() async throws {
    let args = CommandLine.arguments
    guard args.count >= 3 else {
      print("ScanSim OUT COUNT [START] [--trace] [--faults]")
      return
    }
    let dir = URL(fileURLWithPath: args[1], isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    if args[2] == "--replay", args.count == 4, let home = Int(args[3]), (0..<8).contains(home) {
      let scene = try JSONDecoder().decode(
        Scene.self, from: Data(contentsOf: dir.appendingPathComponent("run-\(home).json")))
      let world = SimulatedWorld(home: home, seed: UInt64(home + 1))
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
      let world = SimulatedWorld(home: i % 8, seed: UInt64(i + 1))
      let output = i < 8 ? dir.appendingPathComponent("run-\(i).json") : nil
      try record(await run(world, fault: nil, output: output, trace: args.contains("--trace")))
    }
    if args.contains("--faults") {
      for (i, f) in SimulationFault.allCases.enumerated() {
        let world = SimulatedWorld(home: f == .closedDoor ? 1 : i, seed: UInt64(1001 + i))
        try record(await run(world, fault: f, output: nil, trace: args.contains("--trace")))
      }
    }
  }
}
