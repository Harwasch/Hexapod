import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Offline, synthetic timing stress. No reference speed, offset, fault flag,
// exposure pose or image depth is passed to the tracker.
private struct Delay {
  var state: UInt64
  let constant, drift: Double
  static func draw(_ s: inout UInt64) -> Double {
    s = s &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
    return Double(s >> 11) * 0x1p-52 - 1
  }
  init(seed: UInt64) {
    var s = seed
    constant = 0.12 * Self.draw(&s)
    drift = 0.04 * Self.draw(&s)
    state = s
  }
  mutating func next(_ i: Int, _ count: Int) -> Double {
    constant + drift * Double(i) / Double(count - 1) + 0.020 * Self.draw(&state)
  }
}

private struct Capture {
  let sample: PathSample
  let speed: P
}

// F's one-picture HEVC settings. Consume the response immediately to
// keep memory independent of the duration of the recording.
final class Codec {
  private(set) var bytes = 0
  let task = Process()
  let input = Pipe(), output = Pipe()
  init() throws {
    task.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    task.arguments = ["python3", "tools/drone/e2e/codec.py", "-"]
    task.standardInput = input
    task.standardOutput = output
    try task.run()
  }
  deinit {
    try? input.fileHandleForWriting.close()
    task.waitUntilExit()
  }
  func decode(_ image: CameraFrame) throws -> CameraFrame {
    guard let rgb = image.rgb else { throw DroneFailure.refused("Missing RGB") }
    try input.fileHandleForWriting.write(contentsOf: Data(rgb))
    let data = output.fileHandleForReading.readData(ofLength: 5 + 480 * 270)
    guard data.count == 5 + 480 * 270, data[4] == 1 else { throw DroneFailure.refused("Codec") }
    bytes = data.prefix(4).reversed().reduce(0) { $0 * 256 + Int($1) }
    return CameraFrame(
      time: image.time, width: 480, height: 270, luma: Array(data.dropFirst(5)), lens: image.lens)
  }
}

extension Doorways {
  private static func passage(_ world: SimulatedWorld, _ route: Int, _ n: Int, _ gust: Bool)
    -> Capture
  {
    let s = sample(world, n, route)
    // Differentiate the scripted trajectory at the exposure. A compact
    // lateral disturbance has zero velocity at both endpoints.
    func position(_ t: Double) -> P {
      var p = Passage.doorway.view(world, at: t).position
      let f = min(1, max(0, (t - 8) / 4))
      p.x += (route == 1 ? -0.36 : route == 2 ? 0.36 : 0) * f * f * (3 - 2 * f)
      let u = min(1, max(0, (t - 4.4) / 1.2))
      if gust { p.x += 0.12 * pow(sin(Double.pi * u), 2) }
      return p
    }
    let t = Double(n) / 10
    var body = s.body
    body.position = position(t)
    let speed = (position(t + 0.001) - position(t - 0.001)) / 0.002
    return Capture(
      sample: PathSample(
        n: n, time: s.time, body: body, camera: body, rawTelemetry: s.rawTelemetry), speed: speed)
  }

  private static func home(_ file: String, _ count: Int) throws -> [Capture] {
    let lines = try String(contentsOfFile: file, encoding: .utf8).split(separator: "\n")
    let samples = try lines.map { try JSONDecoder().decode(PathSample.self, from: Data($0.utf8)) }
    guard samples.count == count else { throw DroneFailure.refused("Incomplete home") }
    // F's velocity field is the pilot's request. The saved positions
    // only support a centred finite difference, not instantaneous truth.
    return try samples.enumerated().map { i, s in
      let a = samples[max(0, i - 1)]
      let b = samples[min(samples.count - 1, i + 1)]
      guard s.n == i, b.time > a.time else { throw DroneFailure.refused("Missing picture") }
      return Capture(sample: s, speed: (b.body.position - a.body.position) / (b.time - a.time))
    }
  }

  private static func packet(_ samples: [Capture], _ i: Int, _ lag: Double, _ late: Double)
    -> Telemetry
  {
    let sample = samples[i].sample
    let target = max(0, min(Double(samples.count - 1), Double(i) + 10 * (lag - late)))
    let lo = Int(target)
    let hi = min(lo + 1, samples.count - 1)
    let f = target - Double(lo)
    let a = samples[lo]
    let b = samples[hi]
    let v = a.speed * (1 - f) + b.speed * f
    func yaw(_ p: Pose) -> Double { -2 * atan2(p.rotation.y, p.rotation.w) }
    let y0 = yaw(a.sample.body)
    let y = y0 + (yaw(b.sample.body) - y0).remainder(dividingBy: 2 * Double.pi) * f
    var info = sample.rawTelemetry
    info.receivedAt = sample.time - late
    info.velocity = P(v.x * cos(y) + v.z * sin(y), v.y, -v.x * sin(y) + v.z * cos(y))
    info.attitude = [0, y, 0]
    if let start = a.sample.rawTelemetry.gimbalPitch, let end = b.sample.rawTelemetry.gimbalPitch {
      info.gimbalPitch = start + (end - start) * f
    }
    info.height = a.sample.body.position.y * (1 - f) + b.sample.body.position.y * f - 0.06
    return info
  }

  private static func trial(
    _ tracker: isolated DroneTracker, _ dir: String, _ seed: UInt64, _ route: Int,
    _ homeName: String?, _ shifted: Bool, _ codec: Codec?, _ smoke: Bool
  ) throws -> Int {
    let world = SimulatedWorld(home: 1, seed: seed)
    var initial = world
    if homeName == nil { initial.closeDoor() }
    var scan = ninthSpin(initial)
    scan.keyframes.removeAll { $0.depth.positionBound == 0.06 }
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    var sensor = try VirtualCamera(seed: seed)
    var delay = Delay(seed: seed + UInt64(route))
    let rows: [Capture]
    if let name = homeName {
      rows = try home(dir + "/input/" + name + ".jsonl", name == "in" ? 1675 : 836)
    } else {
      rows = (0..<(route == 4 ? 300 : 150)).map { passage(world, route, $0, shifted) }
    }
    let family = homeName ?? "door"
    let mode = shifted ? "offset" : "original"
    let name = "\(family)-\(seed)-\(route)-\(mode)-\(codec == nil ? "raw":"hevc")"
    var csv =
      "i,region,anchor,lock,error,bound,speed,dv,velocityBound,lag,estimate,sigma,age,geometry,quality,innovation,precise\n"
    var misses = 0
    var locks = 0
    var far = 0
    var inherited = 0.0
    var readings = AircraftReadings(world: world, mode: .realistic)
    var physical = [Double: Double]()
    for (i, row) in rows.enumerated() {
      let shift = shifted ? delay.next(i, rows.count) : 0
      var source = shifted ? packet(rows, i, shift, 0.04) : row.sample.rawTelemetry
      source.receivedAt = row.sample.time - 0.04
      physical[source.receivedAt] = source.receivedAt + shift
      readings.enqueue(source)
    }
    for (i, row) in rows.prefix(smoke && homeName != nil ? 42 : rows.count).enumerated() {
      let s = row.sample
      if homeName == nil && i >= 30
        && world.clearance(at: s.body.position, halfExtents: SimulatedWorld.profile.halfExtents)
          <= 0
      {
        throw DroneFailure.refused("Reference collision")
      }
      let view = world.render(camera: s.camera, time: s.time)
      var frame = homeName == "in" ? view.picture : try sensor.expose(view).0
      if let codec {
        frame = try codec.decode(frame)
        guard let time = try s.receiptTime() else { continue }
        frame.time = time
      }
      let late = shifted ? (i % 53 == 37 ? 0.19 : i % 43 == 31 ? 0.09 : 0) : 0
      if shifted && i % 89 == 61 { continue }
      let info = readings.receive(at: frame.time - late)
      // Score relative clock alignment against the actual delivered
      // packet. This reference never enters the tracker.
      let sampleTime = readings.packet.flatMap { physical[$0.sampledAt] }
      let lag = (sampleTime ?? .nan) - s.time + frame.time - info.receivedAt
      let p = tracker.track(frame, telemetry: info)
      _ = tracker.takeDepth()
      let a = tracker.mapStats!
      let offset = tracker.speedTiming
      let region = homeName == nil && Passage.doorway.region(world, s, view)
      let error = ((p.body?.position ?? P(repeating: .nan)) - s.body.position).norm
      let dv = ((p.velocity ?? .zero) - row.speed).norm
      let bound = p.positionBound(age: 0)
      let vb = 3 * max(0.01, p.velocityError)
      if p.usableLock {
        locks += 1
        if region { far += 1 }
        if !(error <= bound && dv <= vb) || (a.anchored == 0 && bound < inherited) {
          print("MISS", name, i, error, bound, dv, vb, inherited)
          misses += 1
        }
        inherited = bound
      }
      csv +=
        "\(i),\(region ? 1:0),\(a.anchored),\(p.usableLock ? 1:0),\(error),\(bound),\(row.speed.norm),\(dv),\(vb),\(shifted ? lag:Double.nan),\(offset.offset),\(offset.sigma),\(frame.time-info.receivedAt),\(a.geometry),\(a.quality),\(a.innovation),\(a.precise)\n"
    }
    print("Simulated", name, locks, "locks", far, "in room", misses, "misses")
    try csv.write(toFile: dir + "/" + name + ".csv", atomically: true, encoding: .utf8)
    if locks == 0 || (homeName == nil && far == 0) {
      print("NO EVIDENCE", name)
      misses += 1
    }
    return misses
  }
  static func timingReplay() async throws {
    let dir = CommandLine.arguments[2]
    let smoke = CommandLine.arguments.contains("--smoke")
    let codec = smoke ? nil : try Codec()
    var failures = 0
    for shifted in [false, true] {
      for i in 0..<(smoke ? 1 : 20) {
        failures += try await trial(
          DroneTracker(), dir, UInt64(101 + i), i % 5, nil, shifted, nil, smoke)
      }
      for (index, home) in ["in", "optics"].enumerated() {
        failures += try await trial(DroneTracker(), dir, 2, index, home, shifted, nil, smoke)
        if let codec {
          failures += try await trial(DroneTracker(), dir, 2, index, home, shifted, codec, smoke)
        }
      }
    }
    if failures > 0 { exit(1) }
  }
}
