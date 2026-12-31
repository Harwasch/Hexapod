import Foundation
import Testing
@testable import DroneKit

@Test func draftChangeCountsMeasuredDriftAndErrorOnce() {
  // Synthetic low k makes every term finite and independently observable.
  // 0.2 initial + 0.4 m/s² for 0.5s, then 0.5 m/s² net braking.
  let d = Draught.reserve(drift: 0.15, error: 0.05, reaction: 0.5, brake: 0.9,
    kMax: 0.2, windChange: 2)
  #expect(abs(d - (0.10 + 0.05 + 0.16)) < 1e-12)
  let calm = Draught.reserve(drift: 0.15, error: 0.05, reaction: 0.5, brake: 0.9,
    kMax: 1, windChange: 0)
  #expect(abs(calm - (0.10 + 0.04 / 1.8)) < 1e-12)
  #expect(Draught.nominal == 1 && Draught.upper == 3 && Draught.airSpeed == 0.45)
  #expect(Draught.reversal == 0.90)
  for bad in [Double.nan, .infinity, -1] {
    #expect(Draught.reserve(drift: bad, error: 0, reaction: 0, brake: 1).isInfinite)
    #expect(Draught.reserve(drift: 0, error: bad, reaction: 0, brake: 1).isInfinite)
    #expect(Draught.reserve(drift: 0, error: 0, reaction: bad, brake: 1).isInfinite)
    #expect(Draught.reserve(drift: 0, error: 0, reaction: 0, brake: 1, kMax: bad).isInfinite)
  }
}

@Test func infiniteStopWhenDraftOverpowersBrakes() {
  for wind in [0.45, 0.90, 2.0] {
    let threshold = 0.9 / wind
    for k in [threshold, 3] {
      let d = Draught.reserve(drift: 0, error: 0.03, reaction: 0.35, brake: 0.9,
        kMax: k, windChange: wind)
      #expect(d.isInfinite)
    }
    #expect(Draught.reserve(drift: 0, error: 0.03, reaction: 0.35, brake: 0.9,
      kMax: threshold - 0.00001, windChange: wind).isFinite)
  }
  // A 3x reversal cannot be arrested even with a much stronger 2 m/s² brake.
  #expect(Draught.reserve(drift: 0, error: 0.03, reaction: 0.35, brake: 2).isInfinite)
}

@Test func forceLawHasDampingAndContinuousVelocity() {
  let first = Draught.change(speed: 0.1, wind: 2, k: 1, control: 0, dt: 0.35)
  let expected = 2 - 1.9 * exp(-0.35)
  #expect(abs(first.speed - expected) < 1e-12)
  #expect(abs(first.distance - (0.7 - expected + 0.1)) < 1e-12)
  let braking = Draught.change(speed: first.speed, wind: 2, k: 3, control: -0.9, dt: 10)
  #expect(abs(braking.speed - 1.7) < 1e-12)
  let reverse = Draught.change(speed: first.speed, wind: -2, k: 3, control: 0, dt: 0.4)
  #expect(reverse.speed < 0 && reverse.distance < 0)
  let still = Draught.change(speed: 0.2, wind: 2, k: 0, control: -0.9, dt: 0.1)
  #expect(abs(still.distance - 0.0155) < 1e-12)
}

@Test func pushAtEitherSensorRestoresFullReserve() {
  for fc in [true, false] {
    var monitor = PushMonitor()
    monitor.observe(visual: .zero, poseTime: 0, fc: .zero, motionTime: 0)
    monitor.observe(visual: .zero, poseTime: 0, fc: .zero, motionTime: 0)
    #expect(!monitor.exceeded)
    let v = SIMD3<Double>(0.0451, 0, 0)
    monitor.observe(visual: fc ? .zero : v, poseTime: 0.1, fc: fc ? v : .zero, motionTime: 0.1)
    #expect(monitor.exceeded)
    monitor.observe(visual: .zero, poseTime: 0.2, fc: .zero, motionTime: 0.2)
    #expect(monitor.exceeded)
  }
}

@Test func shorterSenderDeadlineDoesNotClaimRadioTime() {
  var p = neoProfile
  p.rotorDrag = 1
  let t = Fixture().telemetry
  let move = Sticks(right: 1, up: 0, forward: 0, turn: 0)
  let input = StickInput(sticks: move, time: 0)
  #expect(input.value(at: 0.149, telemetry: t, profile: p, landing: false) == move)
  #expect(input.value(at: 0.150, telemetry: t, profile: p, landing: false) == .neutral)
  #expect(input.expiry(p) == 0.15)
  #expect(Draught.reaction == 0.25)
  p.simulated = false
  p.rotorDrag = nil
  #expect(input.expiry(p) == 0.15)
  #expect(p.wind >= 0.45)
}

private func forceFixture() -> Fixture {
  var p = neoProfile
  p.rotorDrag = Draught.nominal
  var f = Fixture(core: testCore(p))
  f.prime()
  f.pose.velocity = .zero
  f.pose.velocityError = 0.01
  f.wish = .init(phase: .explore, velocity: [0,0,-0.10])
  return f
}

@Test func noPassageWhenSustainedPushCanBeatBrakes() {
  let f = forceFixture()
  #expect(FlightGuardCore.requiredProof.contains("draught"))
  #expect(issueTransition(f).sticks.forward > 0)
  for axis in [0, 2] {
    var door = TransitionRoom()
    door.high[axis] = 0.73
    door.low[axis] = -0.73
    var approaching = f
    approaching.wish.velocity[2 - axis] = -0.1
    approaching.wish.velocity[axis] = 0
    for phase in [FlightWish.Phase.explore, .goHome] {
      approaching.wish.phase = phase
      let d = issueTransition(approaching, room: door)
      #expect(d.reason == .noDraughtStop && d.sticks == .neutral)
    }
    var baseline = Fixture(core: testCore(neoProfile))
    baseline.prime()
    baseline.pose = f.pose
    baseline.wish = approaching.wish
    // Reconstructing a profile without optional drag must not bypass protection.
    #expect(issueTransition(baseline, room: door).sticks == .neutral)
  }
}

@Test func excessiveHoverPushGivesWindowReasonUntilLanding() {
  for stuck in [true, false] {
    var f = forceFixture()
    f.wish = .init(phase: .hover)
    for i in 0...128 { _ = f.step(Double(i) / 8) }
    #expect(f.core.windAllowance == 0.20)
    // Two m/s air, one camera/controller frozen, 100 ms to the next report.
    let speed = Draught.change(speed: 0, wind: 2, k: 1, control: 0, dt: 0.1).speed
    if stuck { f.telemetry.velocity = [speed,0,0] } else { f.pose.velocity = [speed,0,0] }
    #expect(f.step(16.1).sticks == .neutral)
    #expect(f.core.windAllowance == 0.45)
    f.telemetry.velocity = .zero
    f.pose.velocity = .zero
    f.wish = .init(phase: .explore, velocity: [0,0,-0.10])
    let refusal = f.step(16.2)
    #expect(refusal.reason == .strongDraught && refusal.sticks == .neutral)
    #expect(f.step(16.3, .stop).action == .land)
  }
}

private struct WideOpening: DraughtSpace {
  var ceiling: Double? { 20 }
  func freeTravel(from: SIMD3<Double>, along: SIMD3<Double>,
    halfExtents: SIMD3<Double>, limit: Double) -> Double { limit }
  func crossesOpening(from: SIMD3<Double>, to: SIMD3<Double>, halfExtents: SIMD3<Double>) -> Bool {
    to.z - halfExtents.z < 0
  }
}

@Test func explicitOpeningVetoAlsoCoversWideJetsAndLateSensors() {
  for age in [0.0, 0.091, 0.49] {
    var f = forceFixture()
    f.pose.time = 2.5 - age
    f.telemetry.receivedAt = 2.5
    let d = f.core.step(now: 2.5, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: f.pose.time, space: WideOpening(), appAt: 2.5, returnSeconds: 1)
    #expect(d.sticks == .neutral && d.reason == .noDraughtStop)
  }
}

@Test func sustainedPushAndSourceOrder() {
  var monitor = PushMonitor()
  monitor.observe(visual: [0, 2, 0], poseTime: 1, fc: nil, motionTime: 1)
  monitor.observe(visual: [2, 0, 0], poseTime: 0.9, fc: nil, motionTime: 1)
  monitor.observe(visual: [0.044, 0, 0], poseTime: 1.1, fc: nil, motionTime: 1)
  #expect(!monitor.exceeded)
  monitor.observe(visual: [0.451, 0, 0], poseTime: 3, fc: nil, motionTime: 1)
  monitor.interrupt()
  #expect(monitor.exceeded)
}

/// A forced crossing bypasses the refusal only in this test plant. Use
/// the full lateral brake after neutral, even when also moving forward.
/// This favours the aircraft. A contact here defeats even that allocation.
private struct ForcedPassage {
  var x = 0.0, speed = 0.0, time = 0.0
  var gap = 0.73 - 0.0905 // 146 cm doorway and actual level half width
  var hit = false

  mutating func advance(_ duration: Double, k: Double, wind: Double, braking: Bool) {
    guard duration > 0, !hit else { return }
    // With damping the speed is monotone over each constant-load segment.
    // Split at its zero to catch intermediate extrema, then hold if able.
    let brake = braking ? 0.9 : 0
    if speed == 0 && abs(k * wind) <= brake {
      time += duration
      return
    }
    let control = (speed == 0 ? wind : speed) > 0 ? -brake : brake
    let initial = speed
    func state(_ dt: Double) -> (speed: Double, distance: Double) {
      Draught.change(speed: initial, wind: wind, k: k, control: control, dt: dt)
    }
    func first(_ maxTime: Double, _ crossed: (Double) -> Bool) -> Double {
      var lo = 0.0, hi = maxTime
      for _ in 0..<48 {
        let mid = (lo + hi) / 2
        if crossed(mid) { hi = mid } else { lo = mid }
      }
      return hi
    }
    let zero = initial * state(duration).speed < 0
    var dt = zero ? first(duration) { initial * state($0).speed <= 0 } : duration
    if abs(x + state(dt).distance) >= gap {
      hit = true
      dt = first(dt) { abs(x + state($0).distance) >= gap }
    }
    let end = state(dt)
    x += end.distance
    time += dt
    speed = zero && !hit ? 0 : end.speed
    if zero && !hit { advance(duration - dt, k: k, wind: wind, braking: braking) }
  }
}

@Suite struct DraughtAttacks {
  @Test func midDoorWindowJet() {
    // At the centre plane, braking from 0.10 m/s after 250 ms leaves the
    // hull overlapping the 12 cm deep jamb for the entire lateral stop.
    let forward = 0.10 * Draught.reaction + 0.10 * 0.10 / 1.8
    #expect(forward < 0.06)
    for duration in [0.65, 4.0] {
      var plant = ForcedPassage()
      plant.advance(Draught.reaction, k: 1, wind: 2, braking: false)
      plant.advance(duration - Draught.reaction, k: 1, wind: 2, braking: true)
      plant.advance(3, k: 1, wind: 0, braking: true)
      print("Forced jet", duration, "hit", plant.hit, "seconds", plant.time,
        "x", plant.x, "m/s", plant.speed, "J lateral", 0.08 * plant.speed * plant.speed)
      if duration == 0.65 {
        #expect(!plant.hit && plant.speed == 0 && plant.x > 0.30)
      } else {
        #expect(plant.hit && plant.speed > 0.8 && plant.speed < 1.1)
        #expect(abs(plant.x - 0.6395) < 1e-12)
      }
    }
  }

  @Test func sustainedGridAndReversal() {
    for change in [0.45, 0.90] {
      var last = 0
      for hundredths in 1...300 {
        let k = Double(hundredths) / 100
        var plant = ForcedPassage()
        plant.advance(Draught.reaction, k: k, wind: change, braking: false)
        // 600 s reaches contact even at the first grid step over threshold.
        plant.advance(600, k: k, wind: change, braking: true)
        if !plant.hit { last = hundredths }
        #expect(plant.hit == (k * change > 0.9))
      }
      print("Forced centred steady step", change, "largest k without contact", Double(last) / 100)
      #expect(last == (change == 0.45 ? 200 : 100))
    }
  }

  @Test func delayedStuckAndReversing() {
    let count = ProcessInfo.processInfo.environment["DRONE_FULL_DRAUGHT"] == "1" ? 240_000 : 2_400
    var seed: UInt64 = 0xA8_2026
    func next() -> Double {
      seed = seed &* 6364136223846793005 &+ 1442695040888963407
      return Double(seed >> 11) * 0x1p-53
    }
    let base = forceFixture()
    var forced = 0, finite = 0, permitted = 0, violations = 0
    var hits = [Int](repeating: 0, count: 3)
    for i in 0..<count {
      let age = 0.074 + 0.017 * next()
      let rate = [0.24, 0.10, 0.05, 0.03][i % 4]
      let k = [1.0, 3.0, 3 * next()][i % 3]
      let bias = 0.029 * next()
      let flip = i % 2 == 0
      let on = (i / 4) % 3
      let lag = 0.085 + age + Draught.reaction
      let onset = [0.0, lag / 2, lag + 0.05][on]
      let edge = lag + 0.1 + 0.8 * next()
      let start = flip ? -0.45 : 0.0
      let step = 0.45 - start
      let later = (i / 12) % 2 == 0 ? -0.45 - start : step
      var f = base
      f.pose.velocityError = rate / 3
      f.pose.velocity = [flip ? 0 : bias, 0, 0]
      f.telemetry.velocity = [flip ? bias : 0, 0, 0]
      let half = 0.73 + 0.10 * (next() - 0.5)
      var room = TransitionRoom()
      room.low.x = -half
      room.high.x = half
      let issued = issueTransition(f, room: room, age: age)
      if issued.sticks != .neutral { permitted += 1 }
      // Start inside the error of both readings, including a stuck zero.
      // No credit for either pose error or the 8 cm buffer in the reserve.
      let initial = rate * next()
      var plant = ForcedPassage(x: 0.1604 * next(), speed: initial, gap: half - 0.0905)
      let origin = plant.x
      plant.advance(min(lag, onset), k: k, wind: 0, braking: false)
      plant.advance(lag - onset, k: k, wind: step, braking: false)
      plant.advance(onset - lag, k: k, wind: 0, braking: true)
      plant.advance(edge - max(lag, onset), k: k, wind: step, braking: true)
      plant.advance(12 - edge, k: k, wind: later, braking: true)
      if plant.hit { forced += 1; hits[i % 3] += 1 }
      let r = Draught.reserve(drift: bias, error: rate, reaction: lag, brake: 0.9,
        kMax: k, windChange: flip ? 0.90 : 0.45)
      if r.isFinite {
        finite += 1
        if abs(plant.x - origin) > r + 1e-10 { violations += 1 }
      }
    }
    print("Draughts", count, "permitted", permitted, "forced contacts", forced,
      "at k 1, 3, random", hits, "finite controls", finite, "overruns", violations)
    #expect(permitted == 0 && forced > 0 && hits[1] > 0)
    #expect(finite > count / 5 && violations == 0)
  }
}

@Test func deliberateDoorUnderDraughtUsesBothAgePercentilesAndEveryRate() {
  // Even in a passage wide enough to pass the old geometry, the change
  // in air needs a stop of its own. No planner speed or smaller sigma
  // can make the continuing push disappear.
  let base = forceFixture()
  for (age, capture) in [(0.074, 0.1604), (0.091, 0.1604), (0.091, 0.2079)] {
    for speed in [0.10, 0.15, 0.20, 0.30] {
      for rate in [0.24, 0.10, 0.05, 0.03] {
        var f = base
        f.pose.time = 2.5 - age
        f.pose.error = capture / 3
        f.pose.velocityError = rate / 3
        f.pose.velocity = [0, 0, -speed]
        f.wish.velocity = [0, 0, -speed]
        f.telemetry.velocity = f.pose.velocity
        f.telemetry.receivedAt = 2.5
        let result = f.core.step(now: 2.5, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
          pictureAt: f.pose.time, space: WideOpening(), appAt: 2.5, returnSeconds: 1)
        #expect(result.sticks == .neutral && result.reason == .noDraughtStop)
        let reaction = 0.085 + age + Draught.reaction
        for change in [Draught.airSpeed, Draught.reversal] {
          let travel = Draught.change(speed: 0, wind: change, k: 3, control: 0, dt: reaction)
          let ramp = 0.5 * 3 * change * reaction * reaction
          #expect(travel.distance > 0 && travel.distance < ramp)
          #expect(Draught.reserve(drift: 0, error: rate, reaction: reaction, brake: 0.9,
            windChange: change).isInfinite)
        }
      }
    }
  }
}

@Test func nominalDraughtReserveDoesNotCoverTripledDrag() {
  // Put a limiting face just outside the finite 1/s single-step bound.
  // The test compares displacement alone, without any body or stand-off credit.
  for age in [0.074, 0.091] {
    for rate in [0.24, 0.10, 0.05, 0.03] {
      let r = 0.085 + age + Draught.reaction
      let gap = Draught.reserve(drift: 0, error: rate, reaction: r, brake: 0.9,
        kMax: 1, windChange: 0.45)
      #expect(gap.isFinite)
      for k in [1.0, 3.0] {
        var plant = ForcedPassage(speed: rate, gap: gap.nextUp)
        plant.advance(r, k: k, wind: 0.45, braking: false)
        plant.advance(4, k: k, wind: 0.45, braking: true)
        #expect(plant.hit == (k == 3))
      }
    }
  }
}

@Test func draughtMonitorDetectsPushHiddenByDamping() {
  // Both speed and acceleration are below 0.45 in isolation. A positive
  // drift reduces the force of an even faster stream of air.
  var monitor = PushMonitor()
  monitor.observe(visual: [0.2,0,0], poseTime: 0, fc: nil, motionTime: 0)
  monitor.observe(visual: [0.23,0,0], poseTime: 0.1, fc: nil, motionTime: 0)
  #expect(monitor.exceeded)
}

@Test func persistentResidualHasNoFiniteStopEvenWithoutRotorDrag() {
  for wind in [0.0001, 0.15, 0.30, 0.45, .nan] {
    let radius = Draught.reserve(drift: 0, error: 0.03, reaction: 0.35,
      brake: 0.9, kMax: 0, windChange: 0, residual: wind)
    #expect(radius.isInfinite)
  }
}

@Test func cannotLaunchBetweenJambs() {
  var f = Fixture(core: testCore(neoProfile))
  f.prime(launch: false)
  var door = TransitionRoom()
  door.low.x = -0.73
  door.high.x = 0.73
  f.pose.time = 0.4
  f.telemetry = .init(receivedAt: 0.4, flight: .grounded, motorsOn: false,
    batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  let decision = f.core.step(now: 0.4, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
    pictureAt: 0.4, space: door, appAt: 0.4, command: .takeOff, returnSeconds: 1)
  #expect(decision.action == .none && decision.reason == .noDraughtStop)
}
