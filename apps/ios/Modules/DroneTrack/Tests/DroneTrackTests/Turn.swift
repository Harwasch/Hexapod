import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

// Take off in the scanned home, then turn on the spot at eye level while
// one thing is wrong. The stated turning limit must hold for every picture.
private struct Attack: Sendable {
  var name: String
  var rate = 0.0
  var pitch = 0.0
  var delay = 0.07
  // Part of the picture that stays in sight: left, top, right, bottom.
  var window: [Double]?
  var every = 1
  var scan: @Sendable (inout SpinScan) -> Void = { _ in }
  var lens = SimulatedWorld.lens
  // Least share of the locked pictures that must state a limit.
  var stated = 0.0
}

private func angle(_ a: SIMD4<Double>, _ b: SIMD4<Double>) -> Double {
  // From the difference, which stays exact for small angles.
  let d = (a * b).sum() < 0 ? a + b : a - b
  return 4 * asin(min(1, sqrt((d * d).sum()) / 2))
}

// All depths of the phone pictures wrong by `factor` where `part` says so.
private func stretch(_ factor: Double, _ part: @escaping @Sendable (Int, Double) -> Bool)
  -> @Sendable (inout SpinScan) -> Void
{
  { scan in
    for k in scan.keyframes.indices {
      let w = scan.keyframes[k].depth.width
      for j in scan.keyframes[k].depth.metres.indices
      where part(k, (Double(j % w) + 0.5) / Double(w)) {
        scan.keyframes[k].depth.metres[j] *= Float(factor)
      }
    }
  }
}

private func off(_ x: Double = 1, _ centre: Double = 0) -> Lens {
  let k = SimulatedWorld.lens
  return Lens(fx: k.fx * x, fy: k.fy * x, cx: k.cx + centre, cy: k.cy, calibrated: true)
}

@Test func theTurningLimitHolds() async throws {
  for attack in [
    Attack(name: "hover", stated: 0.9),
    Attack(name: "slow turn", rate: 0.3, stated: 0.6),
    Attack(name: "turn", rate: 0.7, stated: 0.3),
    Attack(name: "fast turn", rate: 1.0),
    Attack(name: "turn, looking down", rate: 0.3, pitch: -0.7),
    Attack(name: "turn, looking up", rate: 0.3, pitch: 0.4),
    Attack(name: "late pictures", rate: 0.3, delay: 0.3),
    Attack(name: "few pictures", rate: 0.3, every: 4),
    Attack(name: "left half", rate: 0.3, window: [0, 0, 0.5, 1]),
    Attack(name: "one corner", window: [0, 0, 0.4, 0.5]),
    Attack(name: "other corner", rate: 0.3, window: [0.6, 0.5, 1, 1]),
    Attack(name: "narrow strip", rate: 0.3, window: [0.35, 0, 0.65, 1]),
    Attack(name: "all depths long", rate: 0.3, scan: stretch(1.024) { _, _ in true }),
    Attack(name: "left halves long", rate: 0.3, scan: stretch(1.024) { _, x in x < 0.5 }),
    Attack(name: "right halves short", rate: 0.3, scan: stretch(0.976) { _, x in x > 0.5 }),
    Attack(name: "every other key short", rate: 0.3, scan: stretch(0.976) { k, _ in k % 2 == 0 }),
    Attack(name: "lens 1 % long", rate: 0.3, lens: off(1.01)),
    Attack(name: "lens centre 1 pixel off", rate: 0.3, lens: off(1, 1.0 / 480)),
  ] {
    for seed in [5, 6] as [UInt64] { try await fly(DroneTracker(), attack, seed) }
  }
}

private func fly(_ tracker: isolated DroneTracker, _ attack: Attack, _ seed: UInt64) throws {
  let world = SimulatedWorld(home: 1, seed: 3)
  var scan = ninthSpin(world)
  attack.scan(&scan)
  try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
  func heading(_ t: Double) -> Double { attack.rate * max(0, t - 3.5) }
  func pitch(_ t: Double) -> Double { attack.pitch * max(0, min(1, t - 2.5)) }
  func height(_ t: Double) -> Double { max(0, min(1.25, 0.6 * (t - 0.5))) }
  func camera(_ t: Double) -> Pose {
    SimulatedWorld.pose(
      at: world.launch.position + [0, height(t), 0], yaw: heading(t), pitch: pitch(t))
  }
  var noise = seed
  var locks = 0
  var limits = [Double]()
  var worst = 0.0
  for n in 0..<90 {
    let t = Double(n) / 10
    guard n < 30 || n % attack.every == 0 else { continue }
    let shown = camera(t - attack.delay)
    var frame = world.render(camera: shown, lens: attack.lens, time: t, rgb: false).picture
    frame.lens = SimulatedWorld.lens
    if let w = attack.window, n >= 30 {
      for i in frame.luma.indices {
        let x = Double(i % frame.width) / Double(frame.width)
        let y = Double(i / frame.width) / Double(frame.height)
        if x < w[0] || y < w[1] || x > w[2] || y > w[3] { frame.luma[i] = 120 }
      }
    }
    frame = Noise.add(frame, &noise)
    let up = t > 0.5
    let heard = t - 0.03
    let climb = (height(heard - 0.05) - height(heard - 0.06)) * 100
    let packet = Telemetry(
      receivedAt: heard, flight: up ? .flying : .grounded, motorsOn: up,
      height: (height(heard) * 10).rounded() / 10, velocity: [0, (climb * 10).rounded() / 10, 0],
      attitude: [0, heading(heard), 0], gimbalPitch: pitch(heard), sourceOrder: UInt64(n + 1))
    let result = tracker.track(frame, telemetry: packet)
    let depth = tracker.takeDepth()
    guard result.usableLock, let pose = result.camera else {
      #expect(result.turnLimit == .infinity && depth == nil)
      continue
    }
    locks += 1
    guard result.turnLimit.isFinite else { continue }
    if let depth { #expect(depth.turnLimit == result.turnLimit) }
    let error = angle(pose.rotation, shown.rotation)
    limits.append(result.turnLimit)
    worst = max(worst, error / result.turnLimit)
    #expect(error <= result.turnLimit, "\(attack.name), picture \(n)")
  }
  limits.sort()
  let middle = limits.isEmpty ? .nan : limits[limits.count / 2] * 180 / .pi
  let top = (limits.last ?? .nan) * 180 / .pi
  print("turning limit, \(attack.name): locks \(locks), stated \(limits.count),",
    String(format: "%.2f to %.2f degrees, error at most %.2f of it", middle, top, worst))
  #expect(Double(limits.count) >= attack.stated * Double(locks))
}
