import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// C's 40 stationary places (Interrupted.swift). No aircraft commands.
// Store one decoded series per finish and place for both real trackers.
private struct SpotFrame: Codable {
  let i: Int
  let time: Double
  let telemetry: Telemetry
}

@main enum Places {
  // The process runs one isolated tracker at a time.
  nonisolated(unsafe) private static var shared: Codec?

  // The offline mirror audit consumes the same phone images, ranges and
  // reported poses as the tracker. Native little-endian Linux data.
  static func references(_ spin: SpinScan, at path: String) throws {
    var data = Data()
    for frame in spin.keyframes {
      let d = frame.depth
      let p = d.camera.position
      let q = d.camera.rotation
      guard d.metres.count == d.width * d.height, frame.picture.luma.count == 480 * 270,
        frame.picture.lens == SimulatedWorld.lens, d.lens == frame.picture.lens
      else { throw DroneFailure.refused("Unexpected spin format") }
      [Int32(d.width), Int32(d.height)].withUnsafeBytes { data.append(contentsOf: $0) }
      [p.x, p.y, p.z, q.x, q.y, q.z, q.w].withUnsafeBytes { data.append(contentsOf: $0) }
      data.append(contentsOf: frame.picture.luma)
      d.metres.withUnsafeBytes { data.append(contentsOf: $0) }
    }
    let file = URL(fileURLWithPath: path)
    if FileManager.default.fileExists(atPath: path) {
      guard try Data(contentsOf: file) == data else { throw DroneFailure.refused("Spin mismatch") }
    } else {
      try data.write(to: file, options: .withoutOverwriting)
    }
  }

  static func test(
    _ tracker: isolated DroneTracker, _ dir: String, _ seed: UInt64, _ spot: Int,
    cold: Bool, python: String, script: String
  ) throws -> String {
    let site = try Site("home", seed: seed)
    let world = site.world
    let spin = site.spin().padSpin
    if spot == 0 && cold { try references(spin, at: dir + "/\(seed).spin") }
    try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
    let key = Double((Int(seed) * 3 + spot * 5) % 8) * .pi / 4
    let yaw = key + 0.105 * Double(spot - 2)
    let forward = P(sin(key), 0, -cos(key))
    let right = P(cos(key), 0, sin(key))
    let origin = spin.launch.position + forward * 0.32 + P(0, 1.32, 0)
    var step = forward * (0.12 + 0.13 * Double(spot)) + right * (seed % 2 == 0 ? -0.19 : 0.19)
    step.y = -0.18 + 0.07 * Double(spot)
    while world.boxes.dropFirst().contains(where: {
      $0.intersects(from: origin, to: origin + step, halfExtents: P(repeating: 0.15))
    }) {
      guard step.norm > 0.1 else { throw DroneFailure.refused("Occupied spot") }
      step *= 0.8
    }
    let prefix = dir + "/\(seed)-\(spot)"
    if !FileManager.default.fileExists(atPath: prefix + ".json") {
      var clock = ScriptClock(world, mode: .realistic)
      var sensor = try VirtualCamera(seed: seed + UInt64(spot) * 83)
      if shared == nil { shared = try Codec("-", python, script) }
      guard let codec = shared else { throw DroneFailure.refused("Codec") }
      var rng = seed
      var pixels = Data()
      var rows = [SpotFrame]()
      for i in 0..<56 {
        let t = Double(i) / 10
        let packet = clock.at(2 * i) { s in
          let u = max(0, min(1, (s - 1.5) / 2))
          let d = u * u * (3 - 2 * u)
          let angle = key + (yaw - key) * d
          let w = step * (3 * u * (1 - u))
          let v = P(w.x * cos(angle) + w.z * sin(angle), w.y, -w.x * sin(angle) + w.z * cos(angle))
          return Telemetry(
            receivedAt: s + 0.25, flight: .flying, motorsOn: true, batteryPercent: 89,
            height: origin.y - spin.launch.position.y + step.y * d,
            velocity: v, attitude: [0, angle, 0],
            gimbalPitch: 0)
        }
        var frame = CameraFrame(
          time: t + 0.25, width: 480, height: 270, luma: [UInt8](repeating: 10, count: 480 * 270),
          lens: SimulatedWorld.lens)
        if i < 15 || i >= 35 {
          let pose = SimulatedWorld.pose(
            at: i < 15 ? origin : origin + step, yaw: i < 15 ? key : yaw)
          let image = world.render(camera: pose, time: t + 0.25)
          let (bytes, decoded) = try codec.roundtrip(sensor.expose(image).0)
          guard let decoded else { throw DroneFailure.refused("HEVC") }
          frame = decoded
          let link = LinkBudget(bytes: bytes, seed: &rng)
          guard link.lost == 0 else { continue }
          frame.time += Double(link.received) / 1000
        } else {
          frame.time += 0.07
        }
        pixels.append(contentsOf: frame.luma)
        rows.append(SpotFrame(i: i, time: frame.time, telemetry: packet))
      }
      try pixels.write(to: URL(fileURLWithPath: prefix + ".y"))
      try JSONEncoder().encode(rows).write(to: URL(fileURLWithPath: prefix + ".json"))
    }
    let rows = try JSONDecoder().decode(
      [SpotFrame].self, from: Data(contentsOf: URL(fileURLWithPath: prefix + ".json")))
    let data = try Data(contentsOf: URL(fileURLWithPath: prefix + ".y"))
    guard data.count == rows.count * 129600 else { throw DroneFailure.refused("Short recording") }
    var csv = ""
    if !cold {
      var pad = ScriptClock(world, mode: .realistic)
      var optics = try VirtualCamera(seed: seed)
      for n in 0..<4 {
        let t = 0.25 + Double(n) * 0.1
        let sample = pad.at(2 * n) { s in
          Telemetry(
            receivedAt: s + 0.25, flight: .grounded, motorsOn: false, batteryPercent: 100,
            height: 0, velocity: .zero, attitude: .zero, gimbalPitch: 0)
        }
        var image = try optics.expose(world.render(camera: spin.launch, time: t)).0
        image.time += 0.07
        let p = tracker.track(image, telemetry: sample)
        let error = p.body.map { ($0.position - spin.launch.position).norm } ?? .nan
        csv +=
          "\(seed),\(spot),0,\(n-35),\(image.time),0,\(p.usableLock ? 1:0),\(error),\(p.positionBound(age:0)),nan,\(3*p.velocityError),\(p.state.rawValue),\(PositionNotice.warning)\n"
      }
    }
    for (n, row) in rows.enumerated() where row.i >= 35 {
      let i = row.i
      let frame = CameraFrame(
        time: row.time, width: 480, height: 270, luma: Array(data[n * 129600..<(n + 1) * 129600]),
        lens: SimulatedWorld.lens)
      let p = tracker.track(frame, telemetry: row.telemetry)
      _ = tracker.takeDepth()
      let truth = origin + step
      let error = p.body.map { ($0.position - truth).norm } ?? .nan
      let speed = p.velocity?.norm ?? .nan
      csv +=
        "\(seed),\(spot),\(cold ? 1:0),\(i-35),\(row.time),\(yaw),\(p.usableLock ? 1:0),\(error),\(p.positionBound(age:0)),\(speed),\(3*p.velocityError),\(p.state.rawValue),\(PositionNotice.warning)\n"
    }
    return csv
  }
  static func main() async throws {
    let a = CommandLine.arguments
    guard a.count == 6, let count = Int(a[5]), (1...40).contains(count) else { exit(2) }
    var csv = "seed,spot,cold,i,time,yaw,lock,error,bound,speed,speedLimit,state,positionWarning\n"
    for n in 0..<count {
      for cold in [true, false] {
        csv += try await test(
          DroneTracker(), a[1], UInt64(n / 5 + 1), n % 5, cold: cold, python: a[3], script: a[4])
      }
    }
    try shared?.finish()
    try csv.write(toFile: a[2], atomically: true, encoding: .utf8)
  }
}
