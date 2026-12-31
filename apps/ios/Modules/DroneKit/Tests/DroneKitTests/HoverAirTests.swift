import Foundation
import Testing
@testable import DroneKit

private func hovering(_ sigma: Double = 0.01) -> Fixture {
  var f = Fixture(core: testCore(neoProfile))
  f.prime()
  f.pose.velocity = .zero
  f.pose.velocityError = sigma
  f.wish = .init(phase: .hover)
  return f
}

private func measure(_ sigma: Double = 0.01) -> Fixture {
  var f = hovering(sigma)
  for i in 0...128 { _ = f.step(Double(i) / 8) }
  return f
}

@Test func hoverBoundNeedsSixteenBlocksAndAddsSensorUncertainty() {
  var f = hovering()
  for i in 0..<128 { _ = f.step(Double(i) / 8) }
  #expect(f.core.windAllowance == 0.45)
  for _ in 0..<200 { _ = f.step(15.875) }
  #expect(f.core.windAllowance == 0.45)
  _ = f.step(16)
  #expect(f.core.windAllowance == 0.20)
  #expect(abs(measure(0.05).core.windAllowance - (0.15 + 0.45 * sqrt(log(40.0) / 32))) < 1e-12)
  #expect(measure(0.11).core.windAllowance == 0.45)
  // A short pulse early in each second must not disappear in an average.
  var pulsed = hovering(0.05)
  for i in 0...128 {
    pulsed.pose.velocity = [i % 8 == 1 ? 0.029 : 0, 0, 0]
    _ = pulsed.step(Double(i) / 8)
  }
  #expect(abs(pulsed.core.windAllowance - (0.179 + 0.45 * sqrt(log(40.0) / 32))) < 1e-12)
}

@Test func largerPushGapLostPoseDistanceAndExpiryRevokeCalm() {
  let ready = measure()
  for i in 0..<5 {
    var f = ready
    if i == 0 { f.pose.velocity = [0.18, 0, 0]; f.telemetry.velocity = f.pose.velocity }
    if i == 1 { f.pose.state = .lost }
    if i == 2 { f.pose.velocity = nil }
    if i == 3 { f.pose.velocityError = 0.08 }
    _ = f.step(i == 4 ? 16.25 : 16.125)
    #expect(f.core.windAllowance == 0.45)
  }
  var f = ready
  for i in 1...32 { _ = f.step(16 + Double(i) / 8) }
  #expect(f.core.windAllowance == 0.45)
  var air = HoverAir()
  for i in 0...129 {
    let t = Double(i) / 8
    air.observe(position: [i == 129 ? 0.501 : 0,0,0], poseAt: t, motionAt: t,
      now: t, hovering: true, speed: 0, error: 0.01)
    if i == 128 { #expect(air.bound == 0.20) }
  }
  #expect(air.bound == nil)
}

@Test func unknownOpeningAndEveryNearbyFaceRestoreFullStopBeforeEntry() {
  let ready = measure()
  for face in 0...6 {
    var f = ready
    f.wish = .init(phase: .explore, velocity: [0,0,-0.25])
    var room = TransitionRoom()
    if face < 3 { room.high[face] = 1.25 }
    else if face < 6 { room.low[face - 3] = -1.25 }
    let now = 17.125
    f.pose.time = now
    f.telemetry.receivedAt = now
    let result = f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: now, space: room, appAt: now, returnSeconds: 1)
    if face == 0 || face == 2 || face == 3 || face == 5 {
      #expect(result.sticks == .neutral && result.reason == .noDraughtStop)
    } else { #expect(result.sticks.forward > 0) }
    #expect(f.core.windAllowance == (face == 6 ? 0.20 : 0.45))
  }
  var f = ready
  f.wish = .init(phase: .explore, velocity: [0,0,-0.25])
  var door = TransitionRoom()
  door.high.x = 0.38 // fits the local allowance, fails even the shortest full-gust stop
  let now = 17.125
  f.pose.time = now
  f.telemetry.receivedAt = now
  let result = f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
    pictureAt: now, space: door, appAt: now, returnSeconds: 1)
  #expect(result.sticks == .neutral && f.core.windAllowance == 0.45)
}

private struct Partition: AirflowSpace {
  var opening = true
  var outside = false
  var ceiling: Double? { 3 }
  func airCell(centre p: SIMD3<Double>, halfWidth h: Double) -> AirCell {
    if p.z + h < -1 && outside { return .unknown }
    if p.z + h < -0.1 && p.z - h > -1 && (!opening || abs(p.x) - h > 0.65) { return .sealed }
    return .surveyed
  }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>,
    halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    let end = p + limit * u
    let entering = min(p.z, end.z) - h.z <= -0.1
    if entering && (!opening || max(abs(p.x), abs(end.x)) + h.x >= 0.65) { return 0 }
    return limit
  }
}

@Test func wallShieldsUnknownButAnOpeningMustBeSurveyedAndMeasuredInLine() {
  let outside = Partition(outside: true)
  #expect(!Airflow.surveyed(at: .zero, radius: 2, in: outside))
  #expect(Airflow.surveyed(at: .zero, radius: 2, in: Partition(opening: false, outside: true)))
  var f = hovering()
  func tick(_ frame: Int, _ room: Partition) {
    let now = 1 + Double(frame) / 8
    f.pose.time = now
    f.telemetry.receivedAt = now
    _ = f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: now, space: room, appAt: now, returnSeconds: 1)
  }
  for i in 0...128 { tick(i, Partition()) }
  #expect(f.core.windAllowance == 0.20)
  f.wish = .init(phase: .explore, velocity: [0,0,-0.1])
  tick(129, Partition())
  #expect(f.core.windAllowance == 0.45 && f.core.rotorWashAllowance == 0.12)
  tick(130, outside)
  #expect(f.core.windAllowance == 0.45)
  var air = HoverAir()
  for i in 0...129 {
    let t = Double(i) / 8
    air.observe(position: [i == 129 ? 0.06 : 0,0,0], poseAt: t, motionAt: t, now: t,
      hovering: true, speed: 0, error: 0.01, direction: [0,0,-1], map: Partition())
    if i == 128 { #expect(air.bound == 0.20) }
  }
  #expect(air.bound == nil)
}

@Test func surfaceWashUsesClosestPossiblePosition() {
  var room = TransitionRoom()
  for (distance, guaranteed) in [(0.68, 0.47), (0.66, 0.35), (0.54, 0.20), (0.39, 0.0)] {
    room.low.y = -distance
    let wash = Airflow.wash(at: .zero, excursion: 0.20, in: room)
    #expect(abs(wash - 0.12 * (1 - guaranteed / 0.47)) < 1e-12)
  }
}

@Test func calmCannotBuyEmergencyRoomOrOverrideFullWash() {
  var f = measure()
  f.wish = .init(phase: .explore, velocity: [0,0,-0.25])
  var room = TransitionRoom()
  room.high.x = 0.41
  let now = 17.125
  f.pose.time = now
  f.telemetry.receivedAt = now
  let d = f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
    pictureAt: now, space: room, appAt: now, returnSeconds: 1)
  #expect(d.sticks == .neutral)
}

@Test func confidenceSpendingSurvivesAbortedHover() {
  var air = HoverAir()
  air.observe(position: .zero, poseAt: 0, motionAt: 0, now: 0,
    hovering: true, speed: 0, error: 0.15)
  air.reset()
  for i in 0...128 {
    let t = 1 + Double(i) / 8
    air.observe(position: .zero, poseAt: t, motionAt: t, now: t,
      hovering: true, speed: 0, error: 0.15)
  }
  let expected = 0.15 + 0.45 * sqrt(log(120.0) / 32)
  #expect(abs((air.bound ?? 0) - expected) < 1e-12)
}

@Test func newlyOpenedPassageCannotInheritClosedDoorMeasurement() {
  for open in [true, false] {
    var air = HoverAir()
    for i in 0...129 {
      let t = Double(i) / 8
      air.observe(position: .zero, poseAt: t, motionAt: t, now: t,
        hovering: i <= 128, speed: 0, error: 0.03, direction: [0,0,-1],
        map: Partition(opening: open || i == 129), footprint: .init(repeating: 0.4))
    }
    #expect((air.bound != nil) == open)
  }
}

@Test func stuckZeroAtBothSensorsNeverBuysMotion() {
  let ready = measure()
  for cap in [0.1, 0.3, 0.5, 1.0] {
    var a = ready, b = hovering()
    a.space.speed = cap
    b.space.speed = cap
    a.wish = .init(phase: .explore, velocity: [0,0,-cap])
    b.wish = a.wish
    let measured = a.step(16.125)
    let cold = b.step(16.125)
    #expect(measured.sticks == cold.sticks)
    #expect(measured.sticks.forward > 0)
  }
}
