import Foundation
import Testing
@testable import DroneKit

let transitionProfile = DroneProfile(model: "Simulated", simulated: true,
  halfExtents: [0.14, 0.06, 0.14], lens: testProfile.lens, gimbalRange: -1.48...1.05,
  fullStick: .init(right: 3, up: 0.8, forward: 3, turn: 1, braking: 1.2, takeOffExcursion: 1.32),
  flightSeconds: 720, speedCap: 3, wind: 0.45)

private func crossing(_ profile: DroneProfile = transitionProfile) -> Fixture {
  var f = Fixture(core: testCore(profile))
  f.prime()
  f.pose.velocity = [0.04, 0, 0]
  f.telemetry.velocity = [-0.035, 0, 0]
  f.wish = .init(phase: .explore, velocity: [0, 0, -0.16], turn: 0.1)
  return f
}

@Test func crossDriftRequiresBothSensorsAndAProvedTransition() {
  var f = crossing()
  #expect(f.step(0).sticks.forward > 0)
  f.space.speed = 1
  #expect(f.step(0.05).sticks.forward > 0)
  var noCameraRate = crossing()
  noCameraRate.pose.velocity = nil
  #expect(noCameraRate.step(0).sticks == .neutral)
  var wrong = crossing()
  wrong.telemetry.velocity = [-0.2, 0, 0]
  wrong.space.speed = 1
  let rejected = wrong.step(0)
  #expect(rejected.reason == .velocityConflict && rejected.sticks == .neutral)
  var yaw = crossing()
  yaw.wish.turn = 0.101
  #expect(yaw.step(0).sticks == .neutral)
  var narrow = crossing()
  narrow.space.distance = 0.01
  #expect(narrow.step(0).sticks == .neutral)
  var stale = crossing()
  #expect(stale.step(0, picture: -0.51).sticks == .neutral)
  var unsupported = crossing(testProfile)
  #expect(unsupported.step(0).sticks == .neutral)
  var real = transitionProfile
  real.simulated = false
  real.proven = FlightGuardCore.requiredProof
  var hardware = crossing(real)
  #expect(hardware.step(0).sticks == .neutral)
}

@Test func conflictBlocksEvenParallelOrStuckReadings() {
  for (visual, fc) in [(0.04, 0.4), (0.4, 0.0), (0.0, 0.4), (-0.1, 0.1)] {
    var f = crossing()
    f.pose.velocity = [0, 0, -visual]
    f.telemetry.velocity = [0, 0, -fc]
    let d = f.step(0)
    #expect(d.reason == .velocityConflict && d.sticks == .neutral)
    #expect(f.step(0.05, .stop).landing)
  }
}

@Test func fasterInputSurvivesInServoEvenWhenReportsLookSlow() {
  var f = crossing()
  f.space.speed = 1.5
  var control = f
  #expect(control.step(0).sticks.forward > 0)
  let original = f.wish
  f.telemetry.velocity = .zero
  f.pose.velocity = .zero
  f.wish = .init(phase: .explore, velocity: [0, 0, -1])
  #expect(f.step(0).sticks.forward > 0.3)
  f.wish = .init(phase: .hover)
  _ = f.step(0.05)
  f.wish = original
  f.telemetry.velocity = [0.04, 0, 0]
  #expect(f.step(0.1).sticks == .neutral)
}

/// An observed rectangular room. Beyond each face is unknown or solid.
/// The map's independent flight ceiling need not coincide with the roof.
struct TransitionRoom: FreeSpace {
  var low = SIMD3<Double>(repeating: -12)
  var high = SIMD3<Double>(repeating: 12)
  var ceiling: Double? = 12
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    let q = p + u * limit
    for i in 0..<3 {
      if min(p[i], q[i]) - h[i] <= low[i] || max(p[i], q[i]) + h[i] >= high[i] { return 0 }
    }
    return limit
  }
}

func issueTransition(_ input: Fixture, room: TransitionRoom = TransitionRoom(), age: Double = 0) -> FlightGuardCore.Decision {
  var f = input
  // Allow the automatic climb to finish before even the oldest test image.
  let now = 2.5
  f.pose.time = now - age
  f.telemetry.receivedAt = now
  return f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
    pictureAt: f.pose.time, space: room, appAt: now, returnSeconds: 1)
}

// The independent witnesses below sit inside the additional stop volume but
// outside every original straight sweep. Each has a nearby passing control.
@Test func reactionIsNeededEvenAfterChangingDirection() {
  let f = crossing()
  var room = TransitionRoom()
  room.high.x = 2.11
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  room.high.x = 1.98
  #expect(issueTransition(f, room: room).sticks == .neutral)
}

@Test func growVelocityErrorsUntilTheEmergencyStopEnds() {
  var f = crossing()
  var room = TransitionRoom()
  room.low.z = -2.2
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  f.pose.velocityError = 0.10
  #expect(issueTransition(f, room: room).sticks == .neutral)
}

@Test func neitherSensorMayDisappearFromTheProof() {
  for swap in [false, true] {
    var f = crossing()
    f.pose.velocity = [swap ? 0.51 : 0.4, 0, 0]
    f.telemetry.velocity = [swap ? 0.4 : 0.51, 0, 0]
    #expect(issueTransition(f).sticks == .neutral)
    f.telemetry.velocity = [0.4, 0, 0]
    f.pose.velocity = [0.4, 0, 0]
    #expect(issueTransition(f).sticks.forward > 0)
  }
}

@Test func emergencyStopCannotCrossPermissionOrExclusion() {
  for x in [2.65, 2.75] {
    let outer = testDraft(rectangle(x: -10...x))
    let hole = testDraft(avoid: [rectangle("hole", x: x...5)])
    for draft in [outer, hole] {
      var f = crossing()
      var mission = Fixture(core: testCore(transitionProfile, draft: draft))
      mission.prime()
      f.core = mission.core
      #expect((issueTransition(f).sticks.forward > 0) == (x == 2.75))
    }
  }
}

@Test func bothCeilingsConstrainEmergencyStops() {
  for y in [1.74, 1.80] {
    let f = crossing()
    #expect((issueTransition(f, room: TransitionRoom(ceiling: y)).sticks.forward > 0) == (y == 1.80))
    var mission = Fixture(core: testCore(transitionProfile, draft: testDraft(height: y)))
    mission.prime()
    var limited = f
    limited.core = mission.core
    #expect((issueTransition(limited).sticks.forward > 0) == (y == 1.80))
  }
}
