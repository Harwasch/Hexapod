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
    // The draught of the climb is checked with the good place first.
    _ = f.step(-0.05)
    f.space.speed = 30
    f.pose.error = 0.5
    let speed = f.step(0).sticks.forward * 3
    if simulated { #expect(speed == 3) }
    else { #expect(speed > 0 && speed <= 1.5) }
  }
}

/// An infinitely long hall. The side wall is occupied and the opposite side unknown.
/// No fresh GPS observation can remove either, or enlarge the pre-existing evidence.
private struct Hall: CoarseFlightSpace {
  var halfWidth = 10.0
  var proved = 1.0
  var ceiling: Double? { 20 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { 5 }
  func freeTravel(from p: SIMD3<Double>, along v: SIMD3<Double>,
    halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    max(abs(p.x), abs(p.x + limit * v.x)) + h.x < halfWidth ? limit : 0
  }
  func preservesClearance(from start: SIMD3<Double>, to end: SIMD3<Double>,
    halfExtents: SIMD3<Double>, provedBy time: Double) -> Bool {
    proved <= time && start.x == end.x && abs(start.x) + halfExtents.x < halfWidth
  }
  func landingShaft(at: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft {
    .clear(surfaceHeight: -1, seenAt: 1.1)
  }
}

private struct Transit {
  var f = Fixture()
  var hall = Hall()
  init(width: Double = 10) {
    hall.halfWidth = width
    f.prime()
    _ = tick(0)
    f.pose.source = .gps
    f.pose.error = 0.5
    f.pose.velocityError = 0.05
    f.pose.velocity = .zero
    f.wish.velocity = [0, 0, -0.5]
  }
  mutating func tick(_ dt: Double, _ command: FlightGuardCore.OperatorCommand = .none,
    age: Double = 0) -> FlightGuardCore.Decision {
    let now = dt + 1
    f.pose.time = now - age
    f.telemetry.receivedAt = now
    return f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: now, space: hall, appAt: now, command: command, returnSeconds: 0)
  }
}

@Test func gpsTransitRequiresPriorContinuousNonApproachProof() {
  for v: SIMD3<Double> in [[0,0,-1], [0,1,0], [0,0,1]] {
    var x = Transit()
    x.f.wish.velocity = v
    #expect(x.tick(0.1).sticks != .neutral)
  }
  for sign in [-1.0, 1.0] {
    var x = Transit()
    x.f.wish = .init(phase: .goHome, velocity: [sign,0,-1])
    #expect(x.tick(0.1).sticks == .neutral)
  }
  var newer = Transit()
  newer.hall.proved = 1.01
  #expect(newer.tick(0.1).sticks == .neutral)
  var none = Fixture()
  none.prime()
  _ = none.step(0)
  none.pose.source = .gps
  none.pose.velocity = .zero
  #expect(none.step(0.1).sticks == .neutral)
}

@Test func gpsCannotLaunchOrAuthorizeDiscretionaryDescent() {
  var f = Fixture()
  f.pose.source = .gps
  f.pose.velocity = .zero
  f.prime(launch: false)
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
    height: 0, velocity: .zero, attitude: .zero)
  #expect(f.step(0, .takeOff).action == .none)
  for phase: FlightWish.Phase in [.land, .done, .explore] {
    var x = Transit()
    x.f.wish = .init(phase: phase, velocity: [0,-1,0])
    let d = x.tick(0.1)
    #expect(d.action == .none && d.sticks == .neutral)
    x.f.telemetry.batteryCritical = true
    #expect(x.tick(0.2).action == .land)
  }
}

@Test func growingErrorLostCameraOrStaleGPSBrakesImmediately() {
  var crossing = Transit(width: 2.5)
  #expect(crossing.tick(0.1).sticks.forward > 0)
  crossing.f.pose.error = 1
  #expect(crossing.tick(0.2).sticks == .neutral)
  var wall = Transit(width: 0.8)
  wall.f.pose.error = 0.001
  #expect(wall.tick(0.1).sticks == .neutral)
  var stale = Transit()
  #expect(stale.tick(0.1).sticks.forward > 0)
  #expect(stale.tick(0.8, age: 0.6).sticks == .neutral)
  #expect(stale.tick(3, age: 0.6).action == .land)
}

@Test func falsePrecisionAndGPSJumpCannotRebaseTheTrack() {
  for gps in [false, true] {
    var x = Transit()
    x.f.pose.source = gps ? .gps : .camera
    x.f.pose.error = gps ? 0.5 : 0.001
    #expect(x.tick(0.1).sticks.forward > 0)
    x.f.pose.body?.position.z = gps ? -0.8 : -0.12
    #expect(x.tick(0.15).sticks == .neutral)
    #expect(x.tick(0.4).sticks == .neutral)
    #expect(x.tick(0.7).sticks == .neutral)
  }
}

@Test func visualReacquisitionMustPersistBeforeClosingDistance() {
  var x = Transit()
  #expect(x.tick(0.1).sticks.forward > 0)
  x.f.pose.source = .camera
  x.f.pose.error = 0.02
  x.f.wish.velocity = [1,0,0]
  #expect(x.tick(0.2).sticks == .neutral)
  #expect(x.tick(0.3).sticks == .neutral)
  #expect(x.tick(0.45).sticks.right > 0)
}

@Test func gpsCannotSpendClearanceAddedAfterCameraLoss() {
  var x = Transit(width: 0.9)
  x.hall.halfWidth = 10
  #expect(x.tick(0.1).sticks == .neutral)
  var y = Transit()
  y.f.telemetry.velocity = [0.5,0,0]
  #expect(y.tick(0.1).sticks == .neutral)
  var z = Transit()
  z.f.pose.velocity = [1,0,0]
  #expect(z.tick(0.1).sticks == .neutral)
}

@Test func gpsStopStaysNeutralWithoutLandingAuthority() {
  var x = Transit()
  #expect(x.tick(0.1).sticks.forward > 0)
  let stop = x.tick(0.15, .stop)
  #expect(stop.sticks == .neutral && stop.needsHelp && stop.action == .none)
  #expect(x.tick(0.2).sticks == .neutral)
  #expect(x.tick(0.25, .landHere).action == .land)
}

@Test func sharedBoundsCoverEveryAdmittedStop() {
  for i in 1...500 {
    let u = Double(i) / 500
    let age = 0.5 * u, travel = 6 * u, wind = 0.45 * (1 - u)
    let slack = 2 + sin(Double(i))
    var pose = Fixture().pose
    pose.error = 0.5 * u
    pose.velocityError = u / 8
    let v = pose.motionLimit(age: age, clearance: slack, travel: travel,
      braking: 1.2, cap: 3, wind: wind)
    if v > 0 {
      #expect(v <= 3)
      #expect((0.35 + age) * v + v * v / 2.4 <= travel)
      #expect(pose.sweepBound(age: age, speed: v, braking: 1.2, wind: wind) <= slack)
    }
  }
}

@Test func visualDriftCannotWalkAStationaryReference() {
  var x = Transit()
  x.f.pose.source = .camera
  x.f.pose.error = 0.005
  for i in 1...60 {
    x.f.pose.body?.position.x = Double(i) * 0.004
    let d = x.tick(Double(i) / 20)
    if i >= 30 { #expect(d.sticks == .neutral) }
  }
}

@Test func firstAirborneFixNeedsLaunchContinuity() {
  var f = Fixture()
  f.prime()
  f.pose.error = 0.001
  f.pose.body?.position.x = 0.6
  #expect(f.step(0).sticks == .neutral)
  #expect(f.step(0.3).sticks == .neutral)
}

@Test func lostLocalizationCannotDelayBatteryReserve() {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  f.pose.state = .lost
  var frozen = f
  f.telemetry.batteryPercent = 15
  let d = f.step(0.05)
  #expect(d.reason == .battery && d.action == .land && d.sticks == .neutral)
  frozen.telemetry.batteryPercent = 100
  #expect(frozen.step(141).action == .land)
}

@Test func confidentlyFrozenCameraCannotResetDisplacement() {
  var x = Transit()
  x.f.pose.source = .camera
  x.f.pose.error = 0.02
  x.f.telemetry.velocity = [0, 0, -0.2]
  for i in 1...35 {
    let d = x.tick(Double(i) * 0.05)
    if i >= 20 { #expect(d.sticks == .neutral) }
  }
}

@Test func sparseFixesCannotWalkAStationaryReference() {
  var x = Transit()
  x.f.pose.source = .camera
  x.f.pose.error = 0.005
  for i in 1...5 {
    x.f.pose.body?.position.x = Double(i) * 0.12
    #expect(x.tick(Double(i) * 0.3).sticks == .neutral)
  }
}
