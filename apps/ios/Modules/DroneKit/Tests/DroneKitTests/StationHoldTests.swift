import Foundation
import Testing
@testable import DroneKit

private typealias V = SIMD3<Double>

private func station(_ profile: DroneProfile = neoProfile, stuck: Int = 0,
  draft: Mission = testDraft(), error: Double = 0.01) -> Fixture {
  var f = Fixture(core: testCore(profile, draft: draft))
  f.prime()
  f.wish = .init(phase: .hover)
  f.pose.velocityError = error
  for i in 0...14 {
    let drift = V(i % 2 == 0 ? 0.05 : 0.048, 0, 0)
    f.pose.velocity = stuck & 1 == 0 ? drift : [0.05,0,0]
    f.telemetry.velocity = stuck & 2 == 0 ? drift : [0.05,0,0]
    f.pose.body?.position.x = Double(i) * 0.005
    _ = f.step(Double(i) / 10)
  }
  f.wish = .init(phase: .explore, velocity: [-0.1,0,0])
  return f
}

private func wall(_ d: Double) -> TransitionRoom {
  var room = TransitionRoom()
  room.high.x = d
  return room
}

@Test func stationDisplacementIncludesReversalAndContinuingTrim() {
  #expect(StationHold.response == 0.35 && StationHold.authority == 6)
  #expect(abs(StationHold.excursion(residual: 0) - 0.648) < 1e-12)
  #expect(abs(StationHold.excursion(residual: 0.30) - 0.72) < 1e-12)
  #expect(StationHold.excursion(residual: 0.10, available: 1.349).isInfinite)
  #expect(StationHold.excursion(residual: 0.10, available: 2.699).isInfinite)
  #expect(StationHold.excursion(residual: .nan).isInfinite)
  #expect(StationHold.excursion(residual: 0, delay: 0.349).isInfinite)
  #expect(FlightGuardCore.requiredProof.contains("station-hold"))
  var real = neoProfile
  real.simulated = false
  real.wind = 0
  #expect(real.wind == 0.45 && !FlightGuardCore.eligible(real))
}

@Test func stationEvidenceExpiresAndNeedsTwoLiveReports() {
  var f = station()
  #expect(f.core.lastingDrift == 0.08)
  #expect(abs(station(error: 0.08).core.lastingDrift - 0.29) < 1e-12)
  for stuck in 1...3 { #expect(station(stuck: stuck).core.lastingDrift == 0.45) }
  let good = f
  for i in 15...19 {
    f.wish = .init(phase: .hover)
    f.pose.velocity = [i % 2 == 0 ? 0.048 : 0.05,0,0]
    _ = f.step(Double(i) / 10)
  }
  #expect(f.core.lastingDrift == 0.45)
  f = good
  f.pose.velocity = [0.051,0,0]
  f.telemetry.velocity = f.pose.velocity
  #expect(f.step(1.5).reason == .strongDraught)
  #expect(f.core.lastingDrift == 0.45)
  f = good
  f.pose.state = .lost
  #expect(f.step(1.5).sticks == .neutral && f.core.lastingDrift == 0.45)
  f = good
  f.telemetry.velocity = .zero
  #expect(f.step(1.5).reason == .velocityConflict && f.core.lastingDrift == 0.45)
  f = good
  f.telemetry.landingDemanded = true
  #expect(f.step(1.5).action == .land && f.core.lastingDrift == 0.45)
  f = good
  #expect(f.step(1.95).sticks == .neutral && f.core.lastingDrift == 0.45)
}

private struct LivingRoom: FreeSpace {
  let speed: Double
  var ceiling: Double? { 1.30 }
  func speedLimit(at p: V, along u: V) -> Double { speed }
  func freeTravel(from p: V, along u: V, halfExtents h: V, limit: Double) -> Double {
    var room = TransitionRoom()
    room.low = [-2, -1.20, -3.60]
    room.high = [2, 1.30, 1.40]
    return room.freeTravel(from: p, along: u, halfExtents: h, limit: limit)
  }
}

@Test func stationCrossesLivingRoomWithDelayedPicturesAndWeakBrake() {
  // Guard and command dynamics in the loop. Synthetic sensor pair with
  // measured F median age/error allowances, no actual tracking or planner.
  for speed in [0.10, 0.30, 0.60] {
    var f = Fixture(core: testCore(neoProfile))
    f.prime()
    f.pose.error = 0.0749 / 3
    f.pose.velocityError = 0.2409 / 3
    let room = LivingRoom(speed: speed)
    var position = V.zero, servo = 0.0, lag = 0.0
    var history = [(V, V)](repeating: (.zero, .zero), count: 4)
    var sent = [0.0, 0.0]
    var peak = 0.0, moves = 0, t = 0.0
    for i in 0..<1200 {
      t = Double(i) * 0.05
      let now = t + 1
      let (p, v) = history[0]
      f.pose.body?.position = p
      f.pose.velocity = v
      f.pose.time = now - 0.073
      f.telemetry.velocity = history[2].1
      f.telemetry.receivedAt = now
      f.wish = .init(phase: i < 30 ? .hover : .explore, velocity: [0,0,-speed])
      let decision = f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
        pictureAt: f.pose.time, space: room, appAt: now, returnSeconds: 1)
      let command = decision.sticks.forward * 3
      peak = max(peak, command)
      if command > 0 { moves += 1 }
      sent.append(command)
      let delivered = sent.removeFirst()
      for _ in 0..<10 {
        lag += (delivered - lag) * (0.005 / 0.075)
        servo += min(0.9, max(-0.9, (lag - servo) / 0.22)) * 0.005
        position.z -= servo * 0.005
      }
      position.x = 0.002 * sin(t * 3)
      history.removeFirst()
      history.append((position, [0.006 * cos(t * 3),0,-servo]))
      if position.z < -2 { break }
    }
    print("HOLD living room", speed, "peak command", peak, "moves", moves, "distance", -position.z, "s", t)
    #expect(position.z <= -2 && peak >= speed - 1e-9)
  }
}

/// Verify the matched table against the actual full-reserve guard probe,
/// including the low-speed cross drift that still triggers the angle veto.
@Test func stationTableAtHomeMedian() {
  final class Probe: FreeSpace, @unchecked Sendable {
    let lock = NSLock()
    let cap: Double
    init(_ cap: Double) { self.cap = cap }
    var probes: [V] = []
    var ceiling: Double? { 1.30 }
    func speedLimit(at p: V, along u: V) -> Double { cap }
    func freeTravel(from p: V, along u: V, halfExtents h: V, limit: Double) -> Double {
      if u.x == 1 && limit == 0.001 { return 0 } // keep maximum wash
      if u.z == -1 { lock.withLock { probes.append(h) } }
      return limit
    }
  }
  for (speed, x, y) in [(0.1, 1.25036546, 0.70766708), (0.3, 1.35853669, 0.88745099),
    (0.6, 1.53928832, 1.15764651)] {
    var f = Fixture(core: testCore(neoProfile))
    f.prime()
    // Already in translation. A jump to 0.60 from neutral would
    // correctly latch the excessive-push veto.
    f.wish.velocity = [0,0,-speed]
    f.pose.velocity = .zero
    #expect(f.step(0).sticks.forward > 0)
    let roll = Double.pi * 0.03 / 180
    f.pose.body?.rotation = [0,0,sin(roll / 2),cos(roll / 2)]
    f.pose.velocity = [0.0118,0,-speed]
    f.telemetry.velocity = [0.0118 * cos(roll), -0.0118 * sin(roll), -speed]
    f.telemetry.height = 1.0083
    f.pose.velocityError = 0.2409 / 3
    f.pose.error = 0.0749 / 3
    f.pose.time = 2.427
    f.telemetry.receivedAt = 2.5
    let map = Probe(hypot(speed, 0.0118))
    let d = f.core.step(now: 2.5, wish: .init(phase: .explore, velocity: [0,0,-speed]),
      pose: f.pose, telemetry: f.telemetry, pictureAt: f.pose.time, space: map, appAt: 2.5, returnSeconds: 1)
    #expect(map.probes.contains { abs($0.x - x) < 1e-7 && abs($0.y - y) < 1e-7 })
    #expect((d.sticks.forward > 0) == (speed > 0.1))
  }
}
