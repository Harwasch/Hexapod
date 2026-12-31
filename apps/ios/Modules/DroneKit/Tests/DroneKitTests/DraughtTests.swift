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
  #expect(Draught.nominal == 1 && Draught.upper == 3 && Draught.airSpeed == 2)
  #expect(Draught.reversal == 4)
  for bad in [Double.nan, .infinity, -1] {
    #expect(Draught.reserve(drift: bad, error: 0, reaction: 0, brake: 1).isInfinite)
    #expect(Draught.reserve(drift: 0, error: bad, reaction: 0, brake: 1).isInfinite)
    #expect(Draught.reserve(drift: 0, error: 0, reaction: bad, brake: 1).isInfinite)
    #expect(Draught.reserve(drift: 0, error: 0, reaction: 0, brake: 1, kMax: bad).isInfinite)
  }
}

@Test func infiniteStopWhenDraftOverpowersBrakes() {
  for wind in [2.0, 4.0] {
    let threshold = 0.9 / wind
    for k in [threshold, 1, 3] {
      let d = Draught.reserve(drift: 0, error: 0.03, reaction: 0.35, brake: 0.9,
        kMax: k, windChange: wind)
      #expect(d.isInfinite)
    }
    #expect(Draught.reserve(drift: 0, error: 0.03, reaction: 0.35, brake: 0.9,
      kMax: threshold.nextDown, windChange: wind).isFinite)
  }
  // A 3x reversal cannot be arrested even with a much stronger 10 m/s² brake.
  #expect(Draught.reserve(drift: 0, error: 0.03, reaction: 0.35, brake: 10).isInfinite)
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
    let v = SIMD3<Double>(0.201, 0, 0)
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
