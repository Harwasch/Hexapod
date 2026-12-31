import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

typealias P = SIMD3<Double>
typealias XYZ = P
extension P {
  var norm: Double { sqrt((self * self).sum()) }
  func cross(_ p: Self) -> Self { .init(y * p.z - z * p.y, z * p.x - x * p.z, x * p.y - y * p.x) }
}

extension Pose {
  func rotate(_ v: P) -> P {
    let r = P(rotation.x, rotation.y, rotation.z)
    return v + 2 * r.cross(rotation.w * v + r.cross(v))
  }
}

@main
enum Doorways {
  static func sample(
    _ world: SimulatedWorld, _ n: Int, _ route: Int, _ readings: inout ScriptClock?
  )
    -> PathSample
  {
    let path = Passage.doorway

    func view(_ t: Double) -> Pose {
      if route == 5 {
        // Brake over 1 s, creep at one quarter of the source
        // rate for 1.5 s, then ease to hover in the unscanned room.
        let u = min(1, max(0, t - 9.3))
        let w = min(0.5, max(0, t - 11.8))
        let tick =
          min(t, 9.3) + u - 0.375 * u * u
          + 0.25 * min(1.5, max(0, t - 10.3)) + 0.25 * w * (1 - w)
        return path.view(world, at: tick)
      }
      if route == 0 || route == 4 { return path.view(world, at: t) }
      let p = path.view(world, at: t).position
      let f = min(1, max(0, (t - 8) / 4))
      let side = (route == 1 ? -0.36 : route == 2 ? 0.36 : 0) * f * f * (3 - 2 * f)
      let yaw = (route == 3 ? 0.9 * sin(Double.pi * f) : side)
      return SimulatedWorld.pose(at: p + P(side, 0, 0), yaw: yaw)
    }
    let t = Double(n) * 0.1
    let body = view(t)
    func source(_ t: Double) -> Telemetry {
      let motion = view(t)
      let v = (motion.position - view(t - 0.05).position) / 0.05
      let a = -2 * atan2(motion.rotation.y, motion.rotation.w)
      let speed = P(v.x * cos(a) + v.z * sin(a), v.y, -v.x * sin(a) + v.z * cos(a))
      return Telemetry(
        receivedAt: t + 0.25, flight: t < 1 ? .grounded : t < 3 ? .takingOff : .flying,
        motorsOn: t >= 1, batteryPercent: 100 - max(0, t) / 7.2,
        height: motion.position.y - world.launch.position.y, velocity: speed, attitude: [0, a, 0],
        gimbalPitch: 0)
    }
    let info = readings?.at(n * 2, truth: source) ?? source(t - 0.04)
    return PathSample(n: n, time: t + 0.25, body: body, camera: body, rawTelemetry: info)
  }

  // Physical input for experiments varying the receiver or its clock.
  // Encode exactly once in TimingReplay or Readings before tracking.
  static func sample(_ world: SimulatedWorld, _ n: Int, _ route: Int) -> PathSample {
    var source: ScriptClock?
    return sample(world, n, route, &source)
  }

  static func replay(_ tracker: isolated DroneTracker, _ seed: UInt64, _ route: Int, _ path: String)
    throws -> Int
  {
    let world = SimulatedWorld(home: 1, seed: seed)
    var closed = world
    closed.closeDoor()
    var scan = ninthSpin(closed)
    scan.keyframes.removeAll { $0.depth.positionBound == 0.06 }
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    var sensor = try VirtualCamera(seed: seed)
    var csv =
      "seed,route,n,region,lock,error,bound,ex,ey,ez,x,y,z,anchor,path,sigma,gain,bx,by,bz,metric,rays,depth,loops,confidence,yaw,stage\n"
    var misses = 0
    var score = DoorwayScore()
    var greatest = 0.0
    var inherited = 0.0
    var readings: ScriptClock? = ScriptClock(world)
    for n in 0..<(route == 4 ? 300 : 150) {
      let r = sample(world, n, route, &readings)
      if n >= 30
        && world.clearance(at: r.body.position, halfExtents: SimulatedWorld.profile.halfExtents)
          <= 0
      {
        throw DroneFailure.refused("Reference collision")
      }
      let view = world.render(camera: r.camera, time: r.time)
      let (image, _) = try sensor.expose(view, outdoor: world.wind != .zero)
      let p = tracker.track(image, telemetry: r.rawTelemetry)
      let depth = tracker.takeDepth()
      let a = tracker.mapStats!
      let region = Passage.doorway.region(world, r, view)
      let d = (p.body?.position ?? P(repeating: .nan)) - r.body.position
      let b = p.positionBound(age: 0)
      score.observe(region: region, locked: p.usableLock)
      if region && p.usableLock { greatest = max(greatest, d.norm / b) }
      // A new local key or a successful local loop is not an
      // observation of the spin frame.
      if p.usableLock {
        if a.anchored == 0 && b < inherited {
          print("SHRANK", seed, route, n, b, inherited)
          misses += 1
        }
        inherited = b
      }
      if p.usableLock && !(d.norm <= b) {
        print("MISS", seed, route, n, d.norm, b)
        misses += 1
      }
      let heading = (p.body?.rotate(P(0, 0, -1))) ?? P(repeating: .nan)
      let truth = r.body.rotate(P(0, 0, -1))
      let yaw = (atan2(heading.x, -heading.z) - atan2(truth.x, -truth.z)).remainder(
        dividingBy: 2 * Double.pi)
      let t = r.body.position
      csv +=
        "\(seed),\(route),\(n),\(region ? 1:0),\(p.usableLock ? 1:0),\(d.norm),\(b),\(d.x),\(d.y),\(d.z),\(t.x),\(t.y),\(t.z),\(a.anchored),\(a.path),\(a.sigma),\(a.speedScale),\(a.bias.x),\(a.bias.y),\(a.bias.z),\(a.metric),\(a.bearings),\(depth == nil ? 0:1),\(a.loops),\(p.confidence),\(yaw),\(a.depthReason)\n"
    }
    try csv.write(toFile: path + "/\(seed)-\(route).csv", atomically: true, encoding: .utf8)
    let availability = score.percent.map { String(format: "%.1f%%", $0) } ?? "no region"
    let failures = misses + score.failures(seed: seed)
    print(
      "Doorway", seed, route, score.locks, score.count, "misses", misses,
      "worst", score.locks == 0 ? "—" : String(greatest), availability,
      failures == 0 ? "PASS" : "FAIL")
    return failures
  }

  static func main() async throws {
    print("Simulated · real DroneTracker", AircraftReadings.Mode.selected.rawValue)
    let path = CommandLine.arguments[1]
    if path == "--cuts" {
      try await cuts(
        DroneTracker(), CommandLine.arguments[2], CommandLine.arguments[3], CommandLine.arguments[4]
      )
      return
    }
    if path == "--ranch" {
      for mode in CommandLine.arguments.dropFirst(4) {
        try await ranch(DroneTracker(), mode, CommandLine.arguments[2], CommandLine.arguments[3])
      }
      return
    }
    if path == "--level" || path == "--level-prefix" {
      let dir = CommandLine.arguments[2]
      try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: false)
      var ok = true
      for i in 1...Int(CommandLine.arguments[3])! {
        let pass = try await level(
          DroneTracker(), seed: UInt64(i), dir: dir, steps: path == "--level" ? 1040 : 300)
        ok = ok && pass
      }
      if !ok { exit(1) }
      return
    }
    if path == "--readings" {
      try await sensorComparison(CommandLine.arguments[2])
      return
    }
    if path == "--timing" {
      try await timingReplay()
      return
    }
    try FileManager.default.createDirectory(atPath: path, withIntermediateDirectories: true)
    var failures = 0
    let count = Int(CommandLine.arguments[2])!
    let first =
      CommandLine.arguments.count > 3 ? Int(CommandLine.arguments[3])! : (count == 1 ? 2 : 101)
    for i in 0..<count {
      failures += try await replay(DroneTracker(), UInt64(i + first), i % 5, path)
    }
    if failures > 0 { exit(1) }
  }
}
