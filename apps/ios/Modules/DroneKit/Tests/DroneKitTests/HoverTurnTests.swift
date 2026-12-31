import DroneKit
import Foundation
import Testing

// Known-empty prism about the current centre. No credit for touching unknown air.
private struct Pocket: FreeSpace {
  var half = SIMD3(0.85, 0.72, 0.85)
  var ceiling: Double? = 10
  func freeTravel(from p: SIMD3<Double>, along v: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double
  {
    let centre = SIMD3(0, 0.28, 0)
    for q in [p - centre, p - centre + v * limit] {
      if (SIMD3(abs(q.x), abs(q.y), abs(q.z)) + h - half).max() > 0 { return 0 }
    }
    return limit
  }
}

private struct Hold {
  var flight: Fixture
  var space = Pocket()
  init() {
    var profile = testProfile
    profile.halfExtents = [0.14, 0.06, 0.14]
    profile.wind = 0.45
    profile.fullStick?.braking = 1.2
    profile.flightSeconds = 720
    flight = Fixture(core: testCore(profile))
    flight.prime()
    #expect(flight.step(0).reason == .explorer)
    flight.telemetry.height = 1.28
    flight.pose.body?.position.y = 0.28
    flight.pose.error = 0.0606
    flight.pose.velocity = .zero
    flight.wish = FlightWish(phase: .hover)
    _ = step(280.8)
    _ = step(280.9)
  }

  mutating func step(_ now: Double, age: Double = 0.15) -> FlightGuardCore.Decision {
    flight.telemetry.receivedAt = now
    flight.pose.time = now - age
    return flight.core.step(now: now, wish: flight.wish, pose: flight.pose,
      telemetry: flight.telemetry, pictureAt: flight.pose.time, space: space,
      appAt: now, returnSeconds: 0)
  }
}

@Test func hoverTurnInPlaceNeedsNoUpwardMotion() {
  var hold = Hold()
  // Zero-speed envelope fits. Inverting a fictitious 1 mm climb inflates
  // its radius past 0.85 m and gives zero travel in every direction.
  let margin = 0.08 + hold.flight.pose.sweepBound(age: 0.15, speed: 0, braking: 1.2, wind: 0.45)
  let radius = hypot(0.14, 0.14) + margin
  #expect(radius < 0.85 && radius + 0.0009 > 0.85)
  #expect(hold.step(281).sticks == .neutral)
  hold.flight.wish = FlightWish(phase: .turn, turn: 0.9, gimbalPitch: -1)
  let decision = hold.step(281.1)
  #expect(decision.reason == .explorer)
  #expect(decision.sticks.turn > 0)
}
