import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// Pull away from rest to 1.2 m/s at 10 Hz. No picture is missing and every
// packet arrives on time, but the speed inside it was measured `late`
// seconds before the picture. A receipt time cannot reveal that.
@Test func lateSpeedCannotMoveAFix() async throws {
  for late in [0.055, 0.15, 0.25, 0.35] {
    for acceleration in [2.0, 3.0] {
      for forward in [false, true] {
        try await pull(DroneTracker(), late, acceleration, forward)
      }
    }
  }
}

private func pull(
  _ tracker: isolated DroneTracker, _ late: Double, _ a: Double, _ forward: Bool
) throws {
  let keys = (0..<8).map { Room.view(Room.pose(0.05 * Double($0)), Double($0)) }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  var seed: UInt64 = 5
  var locked = [Int]()
  for n in 0..<24 {
    let time = 1 + Double(n) / 10
    let t = max(0, time - 2)
    let ramp = min(t, 1.2 / a)
    let x = a * ramp * ramp / 2 + 1.2 * (t - ramp)
    let camera = forward ? Room.pose(0, 0.5 - x) : Room.pose(x - 0.5)
    let frame = Noise.add(Room.view(camera, time).picture, &seed)
    let speed = (min(1.2, max(0, t - late) * a) * 10).rounded() / 10
    let packet = Telemetry(
      receivedAt: time - 0.03, flight: .flying, height: 1.3,
      velocity: forward ? [0, 0, -speed] : [speed, 0, 0], attitude: .zero, gimbalPitch: 0,
      sourceOrder: UInt64(n + 1))
    let result = tracker.track(frame, telemetry: packet)
    guard result.usableLock, let body = result.body else { continue }
    locked.append(n)
    let error = distance(body.position - camera.position)
    #expect(
      error <= result.positionBound(age: 0), "late \(late), \(a) m/s2, picture \(n)")
  }
  // The phone scan stays in view. Refusing everything is no answer.
  #expect(locked.contains(10) && locked.contains(23) && locked.count >= 18, "late \(late), \(a)")
}

// The same late packets while the drone turns away from everything the
// phone scanned. Only points it placed itself can still show a pull.
@Test func lateSpeedBeyondTheScan() async throws {
  try await beyond(DroneTracker(), 0.3)
}

private func beyond(_ tracker: isolated DroneTracker, _ late: Double) throws {
  try tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  // 1 m/s2 up to 0.5 m/s forward, then the same back from 5 s on.
  func speed(_ t: Double) -> Double { max(-0.5, min(0.5, max(0, t - 0.5), 5.5 - t)) }
  var travelled = 0.0
  var own = 0
  for i in 0..<100 {
    let t = Double(i) / 10
    let yaw = min(.pi, 0.5 * travelled)
    let camera = Room.pose(0, -travelled, yaw: -yaw)
    let v = speed(t - late)
    let packet = Telemetry(
      receivedAt: t, flight: .flying, height: 1.3, velocity: [-v * sin(yaw), 0, -v * cos(yaw)],
      attitude: [0, yaw + 0.47, 0], gimbalPitch: 0)
    let result = tracker.track(Room.view(camera, t).picture, telemetry: packet)
    for j in 0..<100 { travelled += speed(t + Double(j) / 1000) / 1000 }
    guard result.usableLock, let body = result.body else { continue }
    if tracker.mapStats?.anchored == 0 { own += 1 }
    #expect(
      distance(body.position - camera.position) <= result.positionBound(age: 0), "picture \(i)")
  }
  #expect(own >= 5)
}

private enum Feed {
  case absent, stale, moving, still
}

// The same view again under fresh sensor noise. Only packets that say the
// drone stands still can make it count.
@Test func aNoisyCopyIsNoNewView() async throws {
  for feed in [Feed.absent, .stale, .moving, .still] {
    try await copies(DroneTracker(), feed)
  }
}

private func copies(_ tracker: isolated DroneTracker, _ feed: Feed) throws {
  let key = Room.view(Room.pose(), 0)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  var seed: UInt64 = 3
  for n in 0...12 {
    var frame = Noise.add(key.picture, &seed)
    frame.time = 1 + Double(n) / 10
    let heard = feed == .stale ? 0 : n
    let packet = Telemetry(
      receivedAt: 0.97 + Double(heard) / 10, flight: .flying, height: 1.3,
      velocity: feed == .moving && n > 0 ? [0.5, 0, 0] : .zero, attitude: .zero, gimbalPitch: 0,
      sourceOrder: UInt64(heard + 1))
    let result = tracker.track(frame, telemetry: feed == .absent ? nil : packet)
    if n == 0 {
      try #require(result.usableLock)
    } else if feed == .still {
      #expect(result.usableLock, "picture \(n)")
    } else if result.usableLock {
      // A packet lost on the way may leave a short doubt, never a lower limit.
      let time = Double(n) / 10 + 0.085
      #expect(feed == .stale && n < 3, "\(feed), picture \(n)")
      #expect(result.positionBound(age: 0) >= 1.6 * time * time)
      #expect(3 * result.velocityError >= 3.2 * time)
    }
  }
}

// Three copies of one picture are one vote, not three.
@Test func copiesCannotConfirmAReturn() async throws {
  for copied in [false, true] { try await comeBack(DroneTracker(), copied) }
}

private func comeBack(_ tracker: isolated DroneTracker, _ copied: Bool) throws {
  let key = Room.view(Room.pose(), 0)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  var seed: UInt64 = 7
  var locks = 0
  for n in 0..<24 {
    let time = 1 + Double(n) / 10
    var frame = Room.view(Room.pose(copied && n > 10 ? 0.04 : 0.002 * Double(n % 5)), time).picture
    if (1...10).contains(n) { frame.luma = .init(repeating: 10, count: frame.luma.count) }
    let result = tracker.track(Noise.add(frame, &seed), telemetry: nil)
    if n == 0 { try #require(result.usableLock) }
    if n > 10 && result.usableLock { locks += 1 }
  }
  #expect(copied ? locks == 0 : locks > 0)
}

// The picture hangs for `gap` seconds while the drone brakes, turns round
// and leaves at 3.2 m/s2. Packets go on, or hang as well.
@Test func aFrozenViewStaysWithinItsLimits() async throws {
  for gap in [0.2, 0.3, 0.5, 0.8] {
    for stale in [false, true] { try await hang(DroneTracker(), gap, stale) }
  }
}

private func hang(_ tracker: isolated DroneTracker, _ gap: Double, _ stale: Bool) throws {
  let keys = (0..<8).map { Room.view(Room.pose(0.05 * Double($0)), Double($0)) }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  let start = 3.0
  let top = min(1.6 * gap, 0.9)
  func speed(_ t: Double) -> Double {
    let u = t - start
    return u < -top / 2 ? 0 : u < 0 ? -2 * u - top : u < gap ? 2 * top * u / gap - top : top
  }
  var seed: UInt64 = 21
  var x = 0.0
  var held: CameraFrame?
  var packet: Telemetry?
  var locks = 0
  for n in 0..<Int(((start + gap - 1) * 10).rounded()) + 5 {
    let t = 1 + Double(n) / 10
    let hung = t > start + 0.01 && t < start + gap - 0.01
    if !hung { held = Room.view(Room.pose(x), t).picture }
    var frame = try #require(held)
    frame.time = t
    if !hung || !stale {
      packet = Telemetry(
        receivedAt: t - 0.03, flight: .flying, height: 1.3,
        velocity: [(speed(t - 0.085) * 10).rounded() / 10, 0, 0], attitude: .zero, gimbalPitch: 0,
        sourceOrder: UInt64(n + 1))
    }
    let result = tracker.track(Noise.add(frame, &seed), telemetry: packet)
    if result.usableLock, let body = result.body {
      if !hung { locks += 1 }
      let error = distance(body.position - Room.pose(x).position)
      #expect(error <= result.positionBound(age: 0), "gap \(gap), at \(t)")
      if t > start + 0.01, t < start + gap + 0.05, let velocity = result.velocity {
        #expect(
          distance(velocity - [speed(t), 0, 0]) <= 3 * result.velocityError, "gap \(gap), at \(t)")
      }
    }
    for j in 0..<100 { x += speed(t + Double(j) / 1000) / 1000 }
  }
  #expect(locks > 15)
}

// A pull sets in under late packets, with three pictures missing or none.
@Test(arguments: [1.0, 2, 3]) func aPullStaysWithinTheSpeedLimit(pull: Double) async throws {
  var worst = 0.0
  for delay in [0.15, 0.25, 0.35] {
    for missing in [0, 3] {
      for ahead in [false, true] {
        for seed in 1...3 as ClosedRange<UInt64> {
          worst = max(worst, try await haul(DroneTracker(), pull, delay, missing, ahead, seed))
        }
      }
    }
  }
  print("speed limit, pull \(pull): error at most \(worst) of it")
}

private func haul(
  _ tracker: isolated DroneTracker, _ pull: Double, _ delay: Double, _ missing: Int, _ ahead: Bool,
  _ seed: UInt64
) throws -> Double {
  let keys = (0..<8).map { Room.view(Room.pose(0.05 * Double($0)), Double($0)) }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  let top = 1.2
  func speed(_ t: Double) -> Double { min(top, pull * max(0, t - 2)) }
  func way(_ t: Double) -> Double {
    let u = min(max(0, t - 2), top / pull)
    return pull * u * u / 2 + top * max(0, t - 2 - top / pull)
  }
  var noise = seed
  var locks = 0
  var worst = 0.0
  for n in 0..<24 where !(11..<(11 + missing)).contains(n) {
    let t = 1 + Double(n) / 10
    let pose = ahead ? Room.pose(0, 0.5 - way(t)) : Room.pose(way(t) - 0.5)
    let heard = (speed(t - delay) * 10).rounded() / 10
    let packet = Telemetry(
      receivedAt: t - 0.03, flight: .flying, height: 1.3,
      velocity: ahead ? [0, 0, -heard] : [heard, 0, 0], attitude: .zero, gimbalPitch: 0,
      sourceOrder: UInt64(n + 1))
    let result = tracker.track(Noise.add(Room.view(pose, t).picture, &noise), telemetry: packet)
    guard result.usableLock, let velocity = result.velocity else { continue }
    locks += 1
    let error = distance(velocity - (ahead ? [0, 0, -speed(t)] : [speed(t), 0, 0]))
    worst = max(worst, error / (3 * result.velocityError))
    #expect(error <= 3 * result.velocityError, "delay \(delay), missing \(missing), at \(t)")
  }
  #expect(locks > 12)
  return worst
}

// A draught carries a hovering drone off. Readings come in steps of
// 10 cm/s with an offset of 4 cm/s, so most of them say zero.
private enum Draught: CaseIterable {
  case steady, sudden, turning
}

@Test(arguments: [0.03, 0.049, 0.06, 0.10]) func aDraughtStaysWithinTheLimit(speed: Double)
  async throws
{
  for kind in Draught.allCases {
    for forward in [false, true] {
      for turn in kind == .steady ? [0, 1, 1.5] : [1, 1.5] {
        try await blow(DroneTracker(), speed, kind, forward, turn)
      }
    }
  }
}

// Fly off and turn away from everything the phone saw. Hover there for 7 s on
// points of our own making. Without a turn the scan stays in view.
private func blow(
  _ tracker: isolated DroneTracker, _ speed: Double, _ kind: Draught, _ forward: Bool,
  _ turn: Double
) throws {
  try tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  var seed: UInt64 = 11
  var p = SIMD3<Double>.zero
  var locks = 0
  let hover = turn / 0.4
  for n in 0..<Int((hover + 7) * 10) {
    let t = Double(n) / 10
    let yaw = min(turn, 0.4 * t)
    func rate(_ t: Double) -> SIMD3<Double> {
      if t < hover { return [0, 0, -0.3] }
      var v = speed
      if kind == .sudden && t < hover + 1 { v = 0 }
      if kind == .turning && t > hover + 2 { v = -speed }
      v += 0.01 * sin(5 * t)  // the sway of any hover
      return forward ? SIMD3(sin(turn), 0, -cos(turn)) * v : SIMD3(cos(turn), 0, sin(turn)) * v
    }
    let camera = Room.pose(p.x, p.z, yaw: -yaw)
    let v = rate(t - 0.085)
    let body = SIMD3(cos(yaw) * v.x + sin(yaw) * v.z, 0, cos(yaw) * v.z - sin(yaw) * v.x)
    let said = ((body - SIMD3(0.04, 0, 0.04)) * 10).rounded(.toNearestOrEven)
    let packet = Telemetry(
      receivedAt: t - 0.03, flight: .flying, height: 1.3, velocity: said / 10,
      attitude: [0, yaw + 0.47, 0], gimbalPitch: 0, sourceOrder: UInt64(n + 1))
    let result = tracker.track(Noise.add(Room.view(camera, t).picture, &seed), telemetry: packet)
    for j in 0..<100 { p += rate(t + Double(j) / 1000) / 1000 }
    guard result.usableLock, let body = result.body else { continue }
    locks += 1
    let error = distance(body.position - camera.position)
    #expect(
      error <= result.positionBound(age: 0),
      "\(kind), \(speed) m/s, forward \(forward), turned \(turn), at \(t)")
  }
  // Beyond the scan the readings' own band soon fills the limit.
  #expect(locks > (turn == 0 ? 60 : 20))
}

enum Noise {
  static func add(_ original: CameraFrame, _ seed: inout UInt64) -> CameraFrame {
    var frame = original
    for i in stride(from: 0, to: frame.luma.count, by: 3) {
      seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
      let n = Int(-3 + 7 * Double(seed >> 33) / Double(1 << 31))
      frame.luma[i] = UInt8(clamping: Int(frame.luma[i]) + n)
    }
    return frame
  }
}

// A climb at 0.6 m/s with exposures 55 to 85 ms before the picture arrives.
// The limit at the arrival time must cover that delay. Later on the limit
// grows with the speed error only: the reader has to move the position on by
// the speed, or add that distance itself.
@Test func aClimbCarriesItsPictureDelay() async throws {
  for delay in [0.055, 0.07, 0.085] { try await climb(DroneTracker(), delay) }
}

private func climb(_ tracker: isolated DroneTracker, _ delay: Double) throws {
  let keys = (0..<8).map { Room.view(Room.pose(0.05 * Double($0)), Double($0)) }
  try tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  func place(_ t: Double) -> Pose {
    var pose = Room.pose(0.1)
    pose.position.y += max(0, min(0.9, 0.6 * (t - 2))) - 0.3
    return pose
  }
  var seed: UInt64 = 11
  var climbing = 0
  for n in 0..<32 {
    let time = 1 + Double(n) / 10
    let frame = Noise.add(Room.view(place(time - delay), time).picture, &seed)
    let heard = time - 0.03
    let up = ((place(heard - 0.05).position.y - place(heard - 0.06).position.y) * 1000).rounded()
    let packet = Telemetry(
      receivedAt: heard, flight: .flying, height: 1.3, velocity: [0, up / 10, 0],
      attitude: .zero, gimbalPitch: 0, sourceOrder: UInt64(n + 1))
    let result = tracker.track(frame, telemetry: packet)
    guard result.usableLock, let body = result.body, let velocity = result.velocity else { continue }
    // Not across a start or a stop: no speed can foretell those.
    for age in [0, 0.1, 0.25] where age == 0 || (time > 2.3 && time + age < 3.5) {
      if age > 0 { climbing += 1 }
      let error = distance(body.position + velocity * age - place(time + age).position)
      #expect(error <= result.positionBound(age: age), "delay \(delay), at \(time), age \(age)")
    }
  }
  #expect(climbing >= 12, "delay \(delay)")
}
