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
    #expect(result.sticks.forward > 0)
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
