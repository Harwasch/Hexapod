import Testing
@testable import DroneKit

@Test func approachKeepsWallsInViewAndWeakLockLevelsImmediately() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.wish = .init(phase: .goHome, gimbalPitch: -1.48)
  #expect(f.step(0).gimbalPitch == -50 * Double.pi / 180)
  f.pose.state = .weak
  let lost = f.step(0.1)
  #expect(lost.gimbalPitch == 0 && lost.sticks == .neutral)
  #expect(f.step(0.2, .stop).gimbalPitch == 0)
}

@Test func aCameraOutageCanRecoverAfterTwoSecondsInsideProvedAir() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  _ = f.step(0)
  f.pose.state = .lost
  for tick in 1...45 {
    let held = f.step(Double(tick) / 20)
    #expect(!held.landing && held.sticks == .neutral && held.action == .none)
  }
  f.pose.state = .locked
  #expect(f.step(2.3).sticks == .neutral)
  #expect(f.step(2.55).sticks.forward > 0)
}

@Test func exhaustedCameraBudgetAsksWithoutBlindLanding() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  _ = f.step(0)
  f.pose.state = .lost
  _ = f.step(0.1)
  let exhausted = f.step(10)
  #expect(exhausted.landing && exhausted.needsHelp && exhausted.action == .none)
  #expect(f.step(11, .landHere).action == .land)
}
