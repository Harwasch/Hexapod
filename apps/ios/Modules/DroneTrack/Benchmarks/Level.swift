import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Simulated. Isolate the height question from F's climbing survey.
// The scorer knows the terrain. Neither map nor altitude above the
// surface is passed to the tracker. The aircraft gauge is launch-relative.
struct Level {
  let world: SimulatedWorld
  var height = 5.0, climb = 10.0, travel = 36.0

  func state(_ t: Double) -> (p: P, yaw: Double, pitch: Double) {
    let a = min(t, 2 * (climb + travel + 6) - t)
    func smooth(_ start: Double, _ duration: Double) -> Double {
      let u = min(1, max(0, (a - start) / duration))
      return u * u * (3 - 2 * u)
    }
    let launch = world.launch.position
    let x = launch.x - 24 * smooth(climb + 5, travel)
    let h = SimulatedWorld.profile.halfExtents.y
    let p = P(x, world.groundHeight(x: x) + h + (height - h) * smooth(1, climb), launch.z)
    return (p, -.pi / 2 * smooth(climb + 1, 4), -1.04 * smooth(climb - 4, 9))
  }

  func source(_ t: Double) -> Telemetry {
    let (p, yaw, pitch) = state(t)
    let v = (p - state(t - 0.05).p) / 0.05
    let phase: Telemetry.Flight =
      t <= 1 || t >= 103 ? .grounded : t < climb + 1 ? .takingOff : t >= 93 ? .landing : .flying
    return Telemetry(
      receivedAt: t + 0.25, flight: phase, motorsOn: phase != .grounded,
      height: p.y - world.launch.position.y, velocity: P(v.x * cos(yaw), v.y, -v.x * sin(yaw)),
      attitude: [0, yaw, 0], gimbalPitch: pitch)
  }
}

extension Doorways {
  static func level(_ tracker: isolated DroneTracker, seed: UInt64, dir: String, steps: Int)
    throws -> Bool
  {
    let world = try SimulatedWorld(site: .property, seed: seed).launching(at: [20, 32.5])
    let route = Level(world: world)
    var spin = ninthSpin(world)
    spin.keyframes.removeAll { $0.depth.positionBound == 0.06 }
    try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
    var sensor = try VirtualCamera(seed: seed)
    var clock = ScriptClock(world, mode: .realistic)
    let codec = try Codec()
    var random = seed
    var csv = "i,west,delivered,lock,anchor,error,bound,sigma\n"
    var previous = world.launch.position
    var safe = 0
    var failures = 0
    var home = 0
    var firstGap: Double?
    var firstLimit: Double?
    for i in 0..<steps {
      let t = Double(i) / 10
      let (p, yaw, pitch) = route.state(t)
      let size = SimulatedWorld.profile.halfExtents
      guard
        world.boxes.dropFirst().allSatisfy({
          !$0.intersects(from: previous, to: p, halfExtents: size)
        })
      else { throw DroneFailure.refused("Collision on level route") }
      previous = p
      let view = world.render(
        camera: SimulatedWorld.pose(at: p, yaw: yaw, pitch: pitch), time: t + 0.25)
      var frame = try codec.decode(sensor.expose(view, outdoor: true).0)
      let link = LinkBudget(bytes: codec.bytes, seed: &random)
      frame.time += Double(link.received) / 1000
      let packet = clock.at(2 * i, truth: route.source)
      let pose = link.lost == 0 ? tracker.track(frame, telemetry: packet) : nil
      _ = tracker.takeDepth()
      let lock = pose?.usableLock == true
      let error = ((pose?.body?.position ?? P(repeating: .nan)) - p).norm
      let bound = pose?.positionBound(age: 0) ?? .infinity
      let stats = tracker.mapStats!
      let west = world.launch.position.x - p.x
      if lock && !(error <= bound && bound.isFinite) {
        failures += 1
        print("MISS", seed, i, error, bound)
      }
      if (150...510).contains(i) {
        if !lock && firstGap == nil { firstGap = west }
        if lock && bound < 1 && error <= bound { safe += 1 }
        if let pose, 3 * pose.error >= 1, pose.error.isFinite, firstLimit == nil {
          firstLimit = west
        }
      }
      if i >= 1030 && lock && stats.anchored != 0 && error <= bound && bound < 1 { home += 1 }
      csv +=
        "\(i),\(west),\(link.lost == 0 ? 1:0),\(lock ? 1:0),\(stats.anchored),\(error),\(bound),\(pose?.error ?? .nan)\n"
    }
    try csv.write(toFile: dir + "/level-\(seed).csv", atomically: true, encoding: .utf8)
    if steps != 1040 {
      print(
        "Simulated 5 m AGL prefix", seed, "usable outbound", safe, "/", steps - 150,
        "first gap m", firstGap as Any, "first metre limit m", firstLimit as Any,
        "no return attempted, misses", failures)
      return failures == 0 && safe * 10 >= 9 * (steps - 150)
    }
    print(
      "Simulated 5 m AGL", seed, "usable outbound", safe, "/361 first gap m", firstGap as Any,
      "first metre limit m", firstLimit as Any, "home", home, "misses", failures)
    return failures == 0 && safe * 10 >= 9 * 361 && home > 0
  }
}
