import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Simulated. A short lift and settle, then three smooth lateral sweeps
// through the same half metre of the scanned room. F home:N is seed N.
private struct Record: Codable {
  let index: Int
  let telemetry: Telemetry
  let time: Double
  let lens: Lens
  let position, velocity: P
}

@main
enum PairedRooms {
  static func path(_ t: Double, _ world: SimulatedWorld) -> (P, P) {
    var p = world.launch.position
    var v = P.zero
    let u = min(1, max(0, (t - 1) / 3))
    p.y += 1.14 * u * u * (3 - 2 * u)
    v.y = 2.28 * u * (1 - u)
    for (i, speed) in [0.1, 0.3, 0.6].enumerated() {
      let a = min(2, max(0, t - 6 - 3 * Double(i))) * Double.pi
      p.x += speed * (1 - cos(a)) / Double.pi
      v.x += speed * sin(a)
    }
    return (p, v)
  }

  static func replay(
    _ tracker: isolated DroneTracker, _ dir: String, _ name: String, _ seed: UInt64
  ) throws -> String {
    let world = SimulatedWorld(home: 1, seed: seed)
    var spin = ninthSpin(world)
    spin.keyframes.removeAll { $0.depth.positionBound == 0.06 }
    try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
    let json = URL(fileURLWithPath: dir + "/home-\(seed).json")
    let y = json.deletingPathExtension().appendingPathExtension("y")
    if name == "old" && !FileManager.default.fileExists(atPath: json.path) {
      var pixels = Data()
      var records = [Record]()
      var clock = ScriptClock(world, mode: .realistic)
      var camera = try VirtualCamera(seed: seed)
      let codec = try Codec()
      var rng = seed
      for i in 0..<160 {
        let t = Double(i) / 10
        let (p, v) = path(t, world)
        let telemetry = clock.at(2 * i) { s in
          let (q, w) = path(s, world)
          return Telemetry(
            receivedAt: s + 0.25, flight: s < 1 ? .grounded : s < 4 ? .takingOff : .flying,
            motorsOn: s >= 1, batteryPercent: 100 - s / 7.2, height: q.y - world.launch.position.y,
            velocity: w, attitude: .zero, gimbalPitch: 0)
        }
        let view = world.render(camera: SimulatedWorld.pose(at: p, yaw: 0), time: t + 0.25)
        let frame = try codec.decode(camera.expose(view).0)
        let link = LinkBudget(bytes: codec.bytes, seed: &rng)
        if link.lost > 0 { continue }
        pixels.append(contentsOf: frame.luma)
        records.append(
          Record(
            index: i, telemetry: telemetry, time: frame.time + Double(link.received) / 1000,
            lens: frame.lens, position: p, velocity: v))
      }
      try pixels.write(to: y)
      try JSONEncoder().encode(records).write(to: json)
    }
    let records = try JSONDecoder().decode([Record].self, from: Data(contentsOf: json))
    let pixels = try Data(contentsOf: y)
    let size = 480 * 270
    guard pixels.count == size * records.count else {
      throw DroneFailure.refused("Missing home pictures")
    }
    var csv = ""
    for (i, r) in records.enumerated() {
      let frame = CameraFrame(
        time: r.time, width: 480, height: 270, luma: Array(pixels[i * size..<(i + 1) * size]),
        lens: r.lens)
      let pose = tracker.track(frame, telemetry: r.telemetry)
      _ = tracker.takeDepth()
      let error = pose.body.map { ($0.position - r.position).norm } ?? .infinity
      let delta = pose.velocity.map { String(($0 - r.velocity).norm) } ?? "NA"
      let speed = r.velocity.norm
      let band =
        speed < 1e-9 ? "rest" : speed >= 0.1 - 1e-9 && speed <= 0.6 + 1e-9 ? "slow" : "transition"
      #if CURRENT
        let t = tracker.positionTerms
        let a = tracker.mapStats!
        let extra =
          "\(3*t.visual),\(3*t.exposure),\(3*t.clock),\(3*t.floor),\(a.anchored),\(a.precise),\(a.innovation)"
      #else
        let extra = ",,,,,,"
      #endif
      csv +=
        "\(seed),\(r.index),\(band),\(pose.usableLock ? 1:0),\(error),\(pose.positionBound(age:0)),\(delta),\(3*max(0.01,pose.velocityError)),\(speed),\(extra)\n"
    }
    try interruption(tracker, world, spin, records, pixels, name)
    return csv
  }

  // Two opposite, indistinguishable trajectories. An exposure at rest
  // is followed by a 300 ms picture interval. On one path acceleration
  // is -1.5, +1.5, +3 m/s² on the successive 100 ms segments. On
  // the other it has the opposite sign. After 200 ms both have speed
  // zero and displacement ±15 mm. The final 100 ms exactly cancels
  // that displacement but leaves velocities ±0.30 m/s. Only the
  // packet at 200 ms survives the interruption. Test instantaneous
  // exposure (short shutter on a static scene), with F's actual
  // delivered image pair. No blurred intermediate images are used.
  private static func interruption(
    _ tracker: isolated DroneTracker, _ world: SimulatedWorld, _ spin: SpinScan,
    _ records: [Record], _ pixels: Data, _ name: String
  ) throws {
    try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
    var sensor = AircraftReadings(world: world, mode: .realistic)
    let step = 0.1
    let count = 480 * 270
    var sample = -5
    var previous = -1
    for (index, r) in records.enumerated() where r.index <= 45 || r.index == 48 {
      let last = r.index == 48
      let stop = last ? 94 : r.index * 2
      while sample <= stop {
        let t = Double(sample) / 20
        if sample <= 90 || sample == 94 {
          let (q, v) = path(t, world)
          sensor.enqueue(
            Telemetry(
              receivedAt: t + 0.25, flight: t < 1 ? .grounded : t < 4 ? .takingOff : .flying,
              motorsOn: t >= 1, batteryPercent: 100 - t / 7.2,
              height: q.y - world.launch.position.y, velocity: v, attitude: .zero, gimbalPitch: 0))
        }
        sample += 1
      }
      let packet = sensor.receive(at: Double(r.index) / 10 + 0.25)
      let picture = CameraFrame(
        time: r.time, width: 480, height: 270,
        luma: Array(pixels[index * count..<(index + 1) * count]), lens: r.lens)
      let result = tracker.track(picture, telemetry: packet)
      _ = tracker.takeDepth()
      if last {
        let age = r.time - packet.receivedAt
        guard previous == 45, let stamp = sensor.packet?.sampledAt,
          abs(stamp - 4.95) < 1e-8, (0...0.15).contains(age),
          result.usableLock, let estimate = result.velocity
        else {
          print("Simulated endpoint", name, world.seed, "unavailable", age)
          return
        }
        let limit = 3 * max(0.01, result.velocityError)
        let end = P(3 * step, 0, 0)
        let worst = max((end - estimate).norm, (-end - estimate).norm)
        print("Simulated endpoint", name, world.seed, "age", age, "limit", limit, "worst", worst)
        #if CURRENT
          guard worst <= limit else {
            throw DroneFailure.refused("Endpoint outside velocity limit")
          }
        #endif
        return
      }
      previous = r.index
    }
    print("Simulated endpoint", name, world.seed, "missing exposure")
  }

  static func main() async throws {
    let dir = CommandLine.arguments[1]
    let name = CommandLine.arguments[2]
    guard let seed = UInt64(CommandLine.arguments[3]) else { throw DroneFailure.refused("Seed") }
    let rows = try await replay(DroneTracker(), dir, name, seed)
    try rows.write(toFile: dir + "/" + name + "-\(seed).csv", atomically: true, encoding: .utf8)
  }
}
