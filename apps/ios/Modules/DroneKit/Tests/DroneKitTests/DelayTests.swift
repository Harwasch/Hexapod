import Testing
@testable import DroneKit

@Test func radialAgeIsChargedExactlyOnce() {
  var pose = Fixture().pose
  pose.error = 0.025
  pose.velocityError = 0.08
  for age in [0.0, 0.075, 0.25, 0.5] {
    for (wind, sigma) in [(0.45, 0.08), (0.0, 0.08), (0.45, 0.01)] {
      pose.velocityError = sigma
      let speed = 0.24, brake = 1.2
      // Arrival -> decision -> delivery -> neutral -> zero speed.
      let elapsed = age + 0.10 + 0.25 + speed / brake
      let radius = 0.075 + wind * 0.085 + (wind + 3 * sigma) * elapsed
      let actual = pose.sweepBound(age: age, speed: speed, braking: brake, wind: wind)
      #expect(abs(actual - radius) < 1e-12)
      let v = pose.motionLimit(age: age, clearance: radius, travel: 10, braking: brake, cap: 1, wind: wind)
      #expect(abs(v - speed) < 1e-7)
      #expect(pose.sweepBound(age: age, speed: v, braking: brake, wind: wind) <= radius)
    }
  }
}

@Test func captureLagCarriesWindAndWashExactlyOnce() {
  let pose = Fixture().pose
  for age in [0.0, 0.074, 0.091, 0.5] {
    for wind in [0.45, 0.57] {
      let bound = pose.sweepBound(age: age, speed: 0.2, braking: 0.9, wind: wind)
      let calm = pose.sweepBound(age: age, speed: 0.2, braking: 0.9, wind: 0)
      #expect(abs(bound - calm - wind * (0.085 + age + 0.35 + 0.2 / 0.9)) < 1e-12)
    }
  }
}
