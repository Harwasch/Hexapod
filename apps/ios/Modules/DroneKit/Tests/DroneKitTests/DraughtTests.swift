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
    #expect(issueTransition(baseline, room: door).sticks != .neutral)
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
