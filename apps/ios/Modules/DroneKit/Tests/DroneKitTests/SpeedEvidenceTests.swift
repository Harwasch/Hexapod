import Testing
@testable import DroneKit

@Test func tightSpeedEvidenceNeedsAgreementAndCannotRemoveGrowth() {
  var f = Fixture(core: testCore(neoProfile))
  f.prime()
  f.wish.velocity = [0,0,-0.1]
  f.pose.velocity = .zero
  f.pose.velocityError = 0
  var room = TransitionRoom()
  // Isolate the speed test immediately beyond the 1 m opening check
  // and capture allowance. A nearby floor retains the full wash.
  room.low.y = -0.85
  let extra = 1 + 0.085 * 0.57
  room.high.x = extra + 0.385
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = extra + 0.41
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = extra + 0.426 // would pass without the speed-error floor
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = extra + 0.439
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  f.pose.velocity = nil
  #expect(issueTransition(f, room: room).sticks == .neutral)
  f.pose.velocity = .zero
  f.pose.velocityError = 0.02
  room.high.x = extra + 0.45
  f.telemetry.velocity = [0,0,-0.029]
  #expect(issueTransition(f, room: room).sticks == .neutral) // reserve the measured stop too
  room.high.x = extra + 0.48
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  f.telemetry.velocity = [0,0,-0.04]
  #expect(issueTransition(f, room: room).sticks == .neutral)
  f.telemetry.velocity = [0,0,-0.061]
  #expect(issueTransition(f).reason == .velocityConflict)
  f.pose.velocityError = .nan
  #expect(issueTransition(f).reason == .stale)
}

@Test func reserveTheWeakerStopAtTheJamb() {
  var f = Fixture(core: testCore(neoProfile))
  f.prime()
  f.pose.velocity = [0,0,-0.3]
  f.telemetry.velocity = f.pose.velocity
  f.pose.velocityError = 0.01
  f.wish.velocity = [0,0,-0.3]
  // Nominal brake requires about 0.61 m here. The weaker stop also
  // needs the full gust during the extra 83 ms of braking.
  var room = TransitionRoom()
  // Isolate the speed test immediately beyond the 1 m opening check
  // and capture allowance. A nearby floor retains the full wash.
  room.low.y = -0.85
  let extra = 1 + 0.085 * 0.57
  room.high.x = extra + 0.64
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = extra + 0.70
  #expect(issueTransition(f, room: room).sticks.forward > 0)
}
