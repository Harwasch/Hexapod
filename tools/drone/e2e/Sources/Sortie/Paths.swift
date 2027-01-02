import DroneKit
import DroneSimulated
import DroneTrack
import Foundation

// Replay-only photographic experiments. These paths issue no flight commands.
// Never use a reference pose to seed a registration.
/// Sample the path at 20 Hz even between pictures. Prime a stationary
/// receiver before exposure zero. The clock never advances on a codec call.
struct ScriptClock {
  private var receiver: AircraftReadings
  private var next = -5
  init(_ world: SimulatedWorld, mode: AircraftReadings.Mode = .selected) {
    receiver = AircraftReadings(world: world, mode: mode)
  }
  mutating func at(_ index: Int, truth: (Double) -> Telemetry) -> Telemetry {
    while next <= index {
      let t = Double(next) / 20
      // The historical comparison had a fixed 40 ms motion lag.
      var sample = truth(t - (receiver.mode == .perfect ? 0.04 : 0))
      sample.receivedAt = t + 0.25
      receiver.enqueue(sample)
      next += 1
    }
    return receiver.receive(at: Double(index) / 20 + 0.25)
  }
}

enum Passage: String, CaseIterable {
  case doorway, glass, lowlight

  var site: Site { get throws { try Site(rawValue) } }

  func view(_ world: SimulatedWorld, at seconds: Double) -> Pose {
    func ramp(_ start: Double, _ duration: Double) -> Double {
      let a = max(0, min(1, (seconds - start) / duration))
      return a * a * (3 - 2 * a)
    }
    let y = 0.06 + 1.19 * ramp(1, 2)
    let travel = ramp(4, 10)
    switch self {
    case .doorway:
      let goal = world.doorway!.z - 2.4
      return SimulatedWorld.pose(at: P(0, y, goal * travel), yaw: 0)
    case .glass:
      let p = P(0.85 * ramp(3, 3), y, 1.2 * ramp(3, 3) - 2.6 * ramp(6, 8))
      return SimulatedWorld.pose(at: p, yaw: .pi / 2 * ramp(3, 3))
    case .lowlight:
      return SimulatedWorld.pose(at: P(0, y, -1.7 * travel), yaw: 0.55 * ramp(4, 6))
    }
  }

  func sample(_ world: SimulatedWorld, n: Int, readings: inout ScriptClock) -> PathSample {
    let t = Double(n) * 0.1
    let pose = view(world, at: t)
    let info = readings.at(n * 2) { t in
      let motion = view(world, at: t)
      let speed = (motion.position - view(world, at: t - 0.05).position) / 0.05
      let yaw = -2 * atan2(motion.rotation.y, motion.rotation.w)
      let v = P(
        speed.x * cos(yaw) + speed.z * sin(yaw), speed.y, -speed.x * sin(yaw) + speed.z * cos(yaw))
      return Telemetry(
        receivedAt: t + 0.25, flight: t < 1 ? .grounded : t < 3 ? .takingOff : .flying,
        motorsOn: t >= 1, batteryPercent: 100 - max(0, t) / 7.2,
        height: motion.position.y - world.launch.position.y,
        velocity: v, attitude: [0, yaw, 0], gimbalPitch: 0)
    }
    return PathSample(n: n, time: t + 0.25, body: pose, camera: pose, rawTelemetry: info)
  }

  func region(_ world: SimulatedWorld, _ r: PathSample, _ frame: SpinScan.Keyframe) -> Bool {
    switch self {
    case .doorway: return r.body.position.z < world.doorway!.z - 0.12
    case .glass:
      // Verify a hit on the rendered side wall, not just proximity.
      let d = frame.depth
      let ray = r.camera.rotate([0, 0, -1])
      let hit = r.camera.position + ray * Double(d.metres[d.width * (d.height / 2) + d.width / 2])
      return world.boxes.contains {
        $0.finish == .glass && abs(hit.x - $0.low.x) < 0.01
          && ($0.low.y...$0.high.y).contains(hit.y) && ($0.low.z...$0.high.z).contains(hit.z)
      }
    case .lowlight: return (4..<12).contains(r.time - 0.25)
    }
  }
}

/// Also compiled into C's passages.sh driver. A door with no fixes is
/// measured zero availability. It must fail the batch after later seeds fly.
struct DoorwayScore {
  private(set) var count = 0
  private(set) var locks = 0
  mutating func observe(region: Bool, locked: Bool) {
    if region {
      count += 1
      if locked { locks += 1 }
    }
  }
  var percent: Double? { count == 0 ? nil : 100 * Double(locks) / Double(count) }
  func failures(seed: UInt64) -> Int {
    locks == 0 || (seed == 2 && count != 53) ? 1 : 0
  }
}

struct DeliveryTime: Codable { let time: Double }

struct PathSample: Codable {
  let n: Int
  let time: Double
  let body, camera: Pose
  let rawTelemetry: Telemetry
  var telemetry: Telemetry?
  var readings: String? = AircraftReadings.Mode.selected.rawValue
  var validMode: Bool {
    (readings ?? "perfect-readings") == AircraftReadings.Mode.selected.rawValue
  }
  var fix: DeliveryTime?
  var link: LinkBudget?

  // A weak estimate can retain the previous lock's timestamp. Replay
  // the camera packet from the exposure clock, never from the estimate.
  func receiptTime() throws -> Double? {
    guard fix != nil else { return nil }
    guard let link, link.lost == 0, (0...1000).contains(link.camera),
      (0...1000).contains(link.radio)
    else { throw DroneFailure.refused("Invalid delivery record") }
    return time + Double(link.received) / 1000
  }
}

private struct Control: Encodable {
  let positionWarning = PositionNotice.warning
  let n: Int
  let time: Double
  let sensor: SensorReading
  let state: PoseEstimate.State
  let lock: Bool
  let error, bound: Double?
  let submitted: Bool
  let region: Bool
  let distance: Double
}

func control(
  _ stage: Stage, input: String, without: String, tracker: isolated DroneTracker = DroneTracker()
) throws {
  try control(
    stage.site, scenario: stage.site.passage, input: input, without: without, tracker: tracker)
}

func control(
  _ site: Site, scenario: Passage?, input: String, without: String,
  tracker: isolated DroneTracker = DroneTracker()
) throws {
  let world = site.world
  let samples: [PathSample]
  if let scenario {
    var readings = ScriptClock(world)
    samples = (0..<150).map { scenario.sample(world, n: $0, readings: &readings) }
  } else {
    let source = try String(contentsOfFile: input, encoding: .utf8)
    samples = try source.split(separator: "\n").map {
      try JSONDecoder().decode(PathSample.self, from: Data($0.utf8))
    }
  }
  guard !samples.isEmpty else { throw DroneFailure.refused("Empty flight") }
  var sensor = try VirtualCamera(seed: world.seed, without: without)
  try tracker.begin(scan: site.spin().padSpin, profile: SimulatedWorld.profile)
  let encoder = JSONEncoder()
  encoder.outputFormatting = .sortedKeys
  // Re-encode every IDR, but preserve the original delivery mask, timing
  // and telemetry even when a different noise level changes packet count.
  let args = CommandLine.arguments
  let codec = args.count >= 7 ? try Codec("-", args[5], args[6]) : nil
  // Paired offline audit only. Preserve the exact pre-codec luma observed
  // on this trajectory, independently of the HEVC tracker control below.
  let raw = try ProcessInfo.processInfo.environment["SORTIE_CONTROL_RAW"].map { path in
    try Data().write(to: URL(fileURLWithPath: path), options: .withoutOverwriting)
    return try FileHandle(forWritingTo: URL(fileURLWithPath: path))
  }
  defer { try? raw?.close() }
  var exercised = 0
  for (n, r) in samples.enumerated() {
    guard r.validMode, n == r.n, abs(r.time - (Double(n) * 0.1 + 0.25)) < 1e-7 else {
      throw DroneFailure.refused("Reordered exposure")
    }
    let image = world.render(camera: r.camera, time: r.time)
    let region = scenario?.region(world, r, image) ?? false
    if region { exercised += 1 }
    let (frame, reading) = try sensor.expose(
      image, outdoor: world.wind != .zero, dim: scenario == .lowlight && region)
    try raw?.write(contentsOf: Data(frame.luma))
    let pose: PoseEstimate
    let submitted: Bool
    if let codec {
      guard var picture = try codec.roundtrip(frame).1 else { throw DroneFailure.notConnected }
      if let stamp = try r.receiptTime() {
        picture.time = stamp
        pose = tracker.track(picture, telemetry: r.telemetry)
        _ = tracker.takeDepth()
        submitted = true
      } else {
        pose = PoseEstimate(time: r.time, state: .lost)
        submitted = false
      }
    } else {
      pose = tracker.track(frame, telemetry: r.rawTelemetry)
      _ = tracker.takeDepth()
      submitted = true
    }
    let distance = world.clearance(
      at: r.body.position, halfExtents: SimulatedWorld.profile.halfExtents)
    if scenario != nil, n >= 30, distance <= 0 { throw DroneFailure.refused("Reference collision") }
    let row = Control(
      n: n, time: r.time, sensor: reading, state: pose.state, lock: pose.usableLock,
      error: pose.body.map { ($0.position - r.body.position).norm },
      bound: pose.usableLock ? pose.positionBound(age: 0) : nil, submitted: submitted,
      region: region, distance: distance)
    var data = try encoder.encode(row)
    data.append(10)
    try FileHandle.standardOutput.write(contentsOf: data)
  }
  try codec?.finish()
  if scenario != nil && exercised == 0 { throw DroneFailure.refused("No exposure in region") }
}
