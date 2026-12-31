import Testing
@testable import DroneKit

@Test func tightSpeedEvidenceNeedsAgreementAndCannotRemoveGrowth() {
  var f = Fixture(core: testCore(neoProfile))
  f.prime()
  f.wish.velocity = [0,0,-0.1]
  f.pose.velocity = .zero
  f.pose.velocityError = 0
  var room = TransitionRoom()
  room.high.x = 0.385
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = 0.41
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = 0.426 // would pass without the speed-error floor
  #expect(issueTransition(f, room: room).sticks == .neutral)
  room.high.x = 0.439
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  f.pose.velocity = nil
  #expect(issueTransition(f, room: room).sticks == .neutral)
  f.pose.velocity = .zero
  f.pose.velocityError = 0.02
  room.high.x = 0.45
  f.telemetry.velocity = [0,0,-0.029]
  #expect(issueTransition(f, room: room).sticks == .neutral) // reserve the measured stop too
  room.high.x = 0.48
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  f.telemetry.velocity = [0,0,-0.04]
  #expect(issueTransition(f, room: room).sticks == .neutral)
  f.telemetry.velocity = [0,0,-0.061]
  #expect(issueTransition(f).reason == .velocityConflict)
  f.pose.velocityError = .nan
  #expect(issueTransition(f).reason == .stale)
}
