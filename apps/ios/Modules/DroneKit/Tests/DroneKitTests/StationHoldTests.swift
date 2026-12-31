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
  f.pose.velocity = .zero
  f.telemetry.velocity = .zero
  #expect(f.step(1.6).sticks == .neutral)
  let lost = f.step(3.55)
  #expect(lost.action == .land && lost.reason == .stale)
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

@Test func stationRetreatOnBothRoomProfiles() {
  for profile in [neoProfile, transitionProfile] {
    let f = station(profile)
    let away = issueTransition(f, room: wall(1.5))
    #expect(away.sticks.right < 0 && away.sticks.forward == 0 && away.sticks.turn == 0)
    #expect(issueTransition(f, room: wall(0.9)).sticks == .neutral)
    var wrong = f
    wrong.wish.velocity = [0,0,-0.1]
    #expect(issueTransition(wrong, room: wall(1.5)).sticks == .neutral)
    wrong.wish.velocity = [-0.1,0,0]
    wrong.wish.turn = 0.001
    #expect(issueTransition(wrong, room: wall(1.5)).sticks == .neutral)
    var door = wall(1.5)
    door.opening = true
    #expect(issueTransition(f, room: door).sticks == .neutral)
    #expect(issueTransition(f, room: wall(1.5), age: 0.16).sticks == .neutral)
    #expect(issueTransition(f, room: wall(1.5), age: 0.1).sticks == .neutral) // repeated frame
    var stuck = f
    stuck.telemetry.velocity = [0.03,0,0]
    #expect(issueTransition(stuck, room: wall(1.5)).sticks == .neutral)
    var corner = wall(1.5)
    corner.high.z = 1.35
    #expect(issueTransition(f, room: corner).sticks == .neutral)
    #expect(issueTransition(f, room: wall(10)).sticks == .neutral)
  }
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

@Test func stationRetreatRemainsInTheMissionAndAboveTheFloor() {
  let f = station()
  var ground = wall(1.5)
  ground.low.y = -0.23
  #expect(issueTransition(f, room: ground).sticks == .neutral)
  var roof = wall(1.5)
  roof.ceiling = 0.23
  #expect(issueTransition(f, room: roof).sticks == .neutral)
  var fence = f
  fence.core.tightenTie(error: 9, displacement: 0)
  #expect(issueTransition(fence, room: wall(1.5)).sticks == .neutral)
  for stuck in 1...3 {
    #expect(issueTransition(station(stuck: stuck), room: wall(1.5)).sticks == .neutral)
  }
  var ordinary = f
  ordinary.wish.velocity = [-0.151,0,0]
  #expect(issueTransition(ordinary, room: wall(1.5)).sticks == .neutral)
  var repeatCommand = f
  repeatCommand.pose.time = 2.5
  repeatCommand.telemetry.receivedAt = 2.5
  for i in 0...1 {
    let now = 2.5 + Double(i) * 0.05
    let d = repeatCommand.core.step(now: now, wish: repeatCommand.wish, pose: repeatCommand.pose,
      telemetry: repeatCommand.telemetry, pictureAt: 2.5, space: wall(1.5), appAt: now, returnSeconds: 1)
    #expect((d.sticks.right < 0) == (i == 0))
  }
}

/// Independent time stepping. Start near the measured refusal edge with
/// either sign of initial error. Include the entire reversed wind history,
/// simultaneous worst residual excursion and loss of camera after issuance.
@Test func stationReachAtEveryInterruption() {
  let count = ProcessInfo.processInfo.environment["DRONE_FULL_DRAUGHT"] == "1" ? 240_000 : 480
  var seed: UInt64 = 47
  func random() -> Double {
    seed = seed &* 6364136223846793005 &+ 1
    return Double(seed >> 11) * 0x1p-53
  }
  var accepted = 0, near = 0, worst = 10.0, contacts = 0
  for profile in [neoProfile, transitionProfile] {
    for error in [0.01, 0.08] {
      let base = station(profile, error: error)
      var lo = 0.85, hi = 1.9
      for _ in 0..<16 {
        let mid = (lo + hi) / 2
        if issueTransition(base, room: wall(mid)).sticks.right < 0 { hi = mid } else { lo = mid }
      }
      #expect(hi < 1.9)
      for i in 0..<(count / 4) {
        let d = hi + 0.20 * random() - 0.1
        let result = issueTransition(base, room: wall(d))
        guard result.sticks.right < 0 else { continue }
        accepted += 1
        if d - hi <= 0.10 { near += 1 }
        let dt = 0.01
        let delay = i % 2 == 0 ? 0.70 : 0.35
        let k = i % 3 == 0 ? 3 : 0.24 + 2.76 * random()
        let age = 0.085
        var initial = 0.05 + (i % 2 == 0 ? 3 : -3) * error
        var x = 0.07 + 0.03 + age * initial
        var gust = 0.0, lag = 0.0, servo = 0.0
        let edge = Int(random() * 60)
        let loss = Int(random() * 25)
        let trim = 0.30 * (0.05 + 3 * error + 0.12)
        let body = (profile.halfExtents * profile.halfExtents).sum().squareRoot()
        for tick in 0..<1000 {
          let input = tick >= 10 && tick < 10 + loss ? 3 * result.sticks.right : 0
          lag += (input - lag) * dt / 0.075
          servo += max(-0.9, min(0.9, (lag - servo) / 0.22)) * dt
          if tick >= 35 { initial -= max(-0.009, min(0.009, initial)) }
          // Equivalent to prior -0.45 changing to +0.45, with the
          // previous compensation still active during the response.
          let acceleration = tick >= edge && tick < edge + Int((delay / dt).rounded()) ? 0.9 * k : 0
          gust += (acceleration - k * gust) * dt
          x += (servo + initial + gust) * dt
          let gap = d - x - trim - body - 0.08
          worst = min(worst, gap)
          if gap <= 0 { contacts += 1; break }
        }
      }
    }
  }
  print("HOLD reach", count, "accepted", accepted, "near", near, "contacts", contacts, "min reserve", worst)
  #expect(accepted > count / 3 && near == accepted && contacts == 0)
  if count >= 100_000 { #expect(accepted >= 100_000) }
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

@Test func stationSingleWallCorrectionReducesOffsetInSteadyFlow() {
  // Independent closed form for a step from still air. The hold has
  // started answering but the aircraft is still moving towards the wall.
  for profile in [neoProfile, transitionProfile] {
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.pose.velocityError = 0.01
    let k = 0.28, delay = 0.35
    func speed(_ t: Double) -> Double {
      0.45 * (exp(-k * max(0, t - delay)) - exp(-k * t))
    }
    func position(_ t: Double) -> Double { 0.45 * min(t, delay) - speed(t) / k }
    var pulse = 0.0
    for i in 0...24 {
      let t = Double(i) * 0.05
      f.pose.body?.position.x = position(t)
      f.pose.velocity = [speed(t),0,0]
      f.telemetry.velocity = [speed(max(0, t - 0.04)),0,0]
      f.telemetry.receivedAt = t + 1
      f.pose.time = t + 1
      f.wish = i < 24 ? .init(phase: .hover) : .init(phase: .explore, velocity: [-0.1,0,0])
      let result = f.core.step(now: t + 1, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
        pictureAt: t + 1, space: wall(1.5), appAt: t + 1, returnSeconds: 1)
      pulse = 3 * result.sticks.right
    }
    #expect(speed(1.2) > 0.03 && pulse < 0)
    var lag = 0.0, servo = 0.0, correction = 0.0
    for i in 0..<1200 {
      let input = (20..<30).contains(i) ? pulse : 0
      lag += (input - lag) * 0.005 / 0.075
      servo += max(-0.9, min(0.9, (lag - servo) / 0.22)) * 0.005
      correction += 0.005 * servo
    }
    let neutral = position(7.2)
    #expect(neutral + correction < neutral - 0.0049)
  }
}
