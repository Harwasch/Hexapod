import Foundation
import Testing
@testable import DroneKit

@Test func sharedLimitAccountsForAllSidesAndStoppingDrift() {
  var p = Fixture().pose
  p.error = 0.5
  p.velocityError = 0.1
  func speed(_ gap: Double, _ travel: Double = 10, _ age: Double = 0, _ wind: Double = 0) -> Double {
    p.motionLimit(age: age, clearance: gap, travel: travel, braking: 1.2, cap: 3, wind: wind)
  }
  #expect(speed(0.5) == 0)
  #expect(speed(10) == 3)
  #expect(speed(2) > speed(2, 10, 0.25))
  #expect(speed(2) > speed(2, 10, 0, 0.2))
  #expect(speed(10, 1) < 1.5)
  for bad in [Double.nan, .infinity, -0.01] {
    #expect(speed(bad) == 0)
    #expect(speed(10, bad) == 0)
    #expect(speed(10, 10, bad) == 0)
    #expect(speed(10, 10, 0, bad) == 0)
    p.velocityError = bad
    #expect(speed(10) == 0)
    p.velocityError = 0.1
  }
}

@Test func openAirUsesCalibrationAndCannotRaiseRealCap() {
  var profile = testProfile
  profile.fullStick = .init(right: 3, up: 1, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.2)
  profile.speedCap = 3
  profile.proven = FlightGuardCore.requiredProof
  for simulated in [true, false] {
    profile.simulated = simulated
    var f = Fixture(core: testCore(profile, draft: testDraft(rectangle(x: -30...30, z: -30...30))))
    f.prime()
    f.space.speed = 30
    f.pose.error = 0.5
    let speed = f.step(0).sticks.forward * 3
    if simulated { #expect(speed == 3) }
    else { #expect(speed > 0 && speed <= 1.5) }
  }
}
