import Foundation
import Testing
@testable import DroneKit

/// Ground that no proof covers, in a room that is otherwise known.
private struct Person {
  var f: Fixture
  var t = 0.0
  init(shaft: LandingShaft = .unknown) {
    f = Fixture()
    f.prime()
    f.showPad = false
    f.wish = .init(phase: .hover)
    f.space.shaft = shaft
    _ = f.step(0)
  }
  /// Fly on at 20 Hz with both sensors in agreement. Returns every action.
  mutating func fly(_ seconds: Double, _ v: SIMD3<Double> = .zero, press: Bool = false) -> [FlightGuardCore.Decision] {
    (0..<Int((seconds * 20).rounded())).map { _ in
      t += 0.05
      f.pose.body?.position += v * 0.05
      f.pose.velocity = v
      f.telemetry.velocity = v
      f.telemetry.height = 1 + (f.pose.body?.position.y ?? 0)
      return f.step(t, press ? .groundClear : .none)
    }
  }
  mutating func press() -> FlightGuardCore.Decision {
    t += 0.05
    return f.step(t, .groundClear)
  }
}
private func lands(_ d: [FlightGuardCore.Decision]) -> Int { d.filter { $0.action == .land }.count }

@Test func personClearLandsWhereNothingProvesTheGround() {
  var p = Person()
  var plain = p
  #expect(plain.f.step(0.05, .land).action == .none)
  let d = p.press()
  #expect(d.action == .land && d.personClear && !d.needsHelp && !d.verifiedLanding)
  // The aircraft did not listen: the same word covers every repeat.
  let again = p.fly(5)
  #expect(lands(again) >= 4 && again.allSatisfy { $0.sticks == .neutral })
}

@Test func personClearEndsWithEveryStatedReason() {
  // Aside. Coming back does not revive it. Errors of 3 cm count twice.
  var p = Person()
  #expect(p.press().action == .land)
  #expect(lands(p.fly(2, [0.1, 0, 0])) == 2)
  _ = p.fly(1, [0.1, 0, 0])
  #expect(lands(p.fly(3, [-0.1, 0, 0])) == 0 && lands(p.fly(2)) == 0)
  // Stop.
  p = Person()
  #expect(p.press().action == .land)
  p.t += 0.05
  #expect(p.f.step(p.t, .stop).action == .none && lands(p.fly(3)) == 0)
  // A climb.
  p = Person()
  #expect(p.press().action == .land)
  _ = p.fly(2, [0, 0.15, 0])
  #expect(lands(p.fly(3)) == 0)
  // Touchdown.
  p = Person()
  #expect(p.press().action == .land)
  let air = p.f.telemetry
  p.f.telemetry.flight = .grounded
  p.f.telemetry.motorsOn = false
  p.f.telemetry.height = 0
  for _ in 0..<80 {
    p.t += 0.05
    _ = p.f.step(p.t)
  }
  p.f.telemetry = air
  #expect(lands(p.fly(3)) == 0)
  // The place lost for more than two seconds, then found again. A short
  // gap asks for nothing blindly, and the word still stands after it.
  for (gap, stands) in [(1.0, true), (2.5, false)] {
    p = Person()
    #expect(p.press().action == .land)
    p.f.pose.state = .lost
    #expect(lands(p.fly(gap)) == 0)
    p.f.pose.state = .locked
    #expect((lands(p.fly(2)) > 0) == stands, "\(gap)")
  }
  // Thirty seconds without a new press. A new press renews it.
  p = Person()
  #expect(p.press().action == .land)
  #expect(lands(p.fly(29)) > 20)
  var renewed = p
  #expect(lands(p.fly(4)) <= 1 && lands(p.fly(3)) == 0)
  _ = renewed.press()
  #expect(lands(renewed.fly(5)) >= 4)
}

@Test func personClearNeverBecomesForce() {
  // Every tick a press, in every state of a stalled descent.
  for flight in [Telemetry.Flight.flying, .landing] {
    var p = Person()
    #expect(p.press().action == .land)
    p.f.core.landAccepted(at: p.t + p.f.offset)
    p.f.telemetry.flight = flight
    var old = p
    let all = p.fly(20, press: true)
    #expect(all.allSatisfy { $0.action == .none || $0.action == .land })
    #expect(lands(all) <= 20)
    // The emergency press keeps its old meaning.
    #expect(old.f.step(old.t + 0.05, .landHere).action == .forceLand)
  }
  // The aircraft asks whether the ground is clear: that is the question answered.
  var p = Person()
  #expect(p.press().action == .land)
  p.f.core.landAccepted(at: p.t + p.f.offset)
  p.f.telemetry.flight = .landing
  p.f.telemetry.confirmationRequestedAt = p.t + p.f.offset + 1
  p.t += 1
  #expect(p.press().action == .confirmLanding)
}

@Test func personClearReplacesNoOtherRule() {
  // Something seen below.
  var p = Person(shaft: .blocked)
  #expect(p.press().action == .none && lands(p.fly(3, press: true)) == 0)
  // Something arrives below after the press.
  p = Person()
  #expect(p.press().action == .land)
  p.f.space.shaft = .blocked
  #expect(lands(p.fly(3)) == 0)
  // No room at the sides.
  p = Person()
  p.f.space.halfWidth = 0.15
  #expect(p.press().action == .none && lands(p.fly(1)) == 0)
  // The place is not known when the person presses, and the word is not kept.
  p = Person()
  p.f.pose.state = .lost
  #expect(p.press().action == .none)
  p.f.pose.state = .locked
  #expect(lands(p.fly(2)) == 0)
  // The reserve, the aircraft and silence still decide for themselves.
  p = Person()
  p.f.telemetry.batteryPercent = 20
  let d = p.fly(0.05)
  #expect(d[0].action == .land && !d[0].personClear)
}

/// For "Keep below clear": true in the very tick of the command, and it stays.
@Test func landSentShowsInTheSameTick() {
  // Stop over ground nobody has proved hovers, and comes down at the reserve.
  var p = Person()
  let stop = p.f.step(0.05, .stop)
  p.t = 0.05
  #expect(stop.reason == .stopped && stop.landing && !stop.landSent)
  #expect(p.fly(1).allSatisfy { !$0.landSent })
  p.f.telemetry.batteryPercent = 20
  let down = p.fly(0.5)
  #expect(down[0].action == .land && down[0].reason == .stopped)
  #expect(down.allSatisfy { $0.landSent && !$0.landApproved })
  p = Person()
  #expect(p.press().landApproved)
  #expect(p.fly(0.5).allSatisfy { $0.landSent && $0.landApproved })
  p = Person()
  let here = p.f.step(0.05, .landHere)
  #expect(here.landSent && here.landApproved)
}
