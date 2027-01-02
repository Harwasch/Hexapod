import Foundation
import Testing
@testable import DroneKit

// One test for each check of the guard that no other test missed. Names and
// reasons: the mutation scripts in Experiments/mutations.

/// Open except for a wall across +x and a lid on tall boxes or long climbs.
private struct Room: FreeSpace {
  var wall = 30.0, tall = 30.0, climb = 30.0
  var ceiling: Double? { 10 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    if max(p.x, p.x + u.x * limit) + h.x >= wall || h.y >= tall { return 0 }
    return u.y > 0.9 && limit > climb ? 0 : limit
  }
}

private extension Fixture {
  mutating func fly(_ t: Double, in room: Room, budget: Double? = 0) -> FlightGuardCore.Decision {
    telemetry.receivedAt = 1 + t
    pose.time = 1 + t
    return core.step(now: 1 + t, wish: wish, pose: pose, telemetry: telemetry, pictureAt: 1 + t,
      space: room, appAt: 1 + t, returnSeconds: budget)
  }
}

private func rig(_ seconds: Double = 2400) -> Fixture {
  var profile = testProfile
  profile.flightSeconds = seconds
  var f = Fixture(core: testCore(profile))
  f.prime()
  f.showPad = false
  f.wish = .init(phase: .hover)
  f.pose.velocityError = 0.01
  f.pose.velocity = .zero
  return f
}

/// A short climb fits under the shelf, the whole one does not.
@Test func survivorClimbNeedsTheWholeShaft() {
  for shelf in [30.0, 0.13] {
    var profile = testProfile
    profile.gimbalRange = -1.48...1.05
    profile.lens.fx = 0.55
    profile.lens.fy = 0.55 * 16 / 9
    profile.halfExtents = [0.14, 0.06, 0.14]
    profile.flightSeconds = 2400
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.pose.velocityError = 0.01
    f.pose.velocity = .zero
    f.wish = .init(phase: .land)
    var up = 0.0
    for i in 0..<100 { up = max(up, f.fly(Double(i) / 20, in: Room(climb: shelf)).sticks.up) }
    #expect((up > 0) == (shelf > 1), "\(shelf) \(up)")
  }
}

/// The camera stands still, the controller travels. No hold sits that out:
/// two seconds, in any room.
@Test func survivorFrozenCameraGetsTwoSeconds() {
  var f = rig(), doubted: Double?, land: Double?
  for i in 0..<400 where land == nil {
    let t = Double(i) / 20
    f.telemetry.velocity = [t > 1 ? 0.08 : 0, 0, 0]
    let d = f.fly(t, in: Room())
    if d.reason == .stale { doubted = doubted ?? t }
    if d.action == .land { land = t }
  }
  #expect(doubted != nil && land != nil && land! - doubted! < 3.2, "\(doubted ?? -1) \(land ?? -1)")
}

@Test func survivorHoldIsReplacedOnlyByATighterFixInsideIt() {
  let hold = HoldProof(time: 1, height: 1, position: .zero, error: 0.03, speed: 0, command: 0,
    gap: 0, side: 0, map: Room(), boundary: MissionGuard(testControls))
  var fix = PoseEstimate(time: 1.1, state: .locked,
    body: Pose(position: .zero, rotation: [0, 0, 0, 1]), error: 0.01, confidence: 1)
  #expect(hold.contains(fix, bound: 0.03, now: 1.1, profile: testProfile))
  #expect(!hold.contains(fix, bound: 0.2, now: 1.1, profile: testProfile))
  fix.body?.position.x = 1
  #expect(!hold.contains(fix, bound: 0.03, now: 1.1, profile: testProfile))
}

/// Ten centimetres between the two heights make the hold taller, so it is
/// full earlier.
@Test func survivorHeightGapIsPaidByTheHold() {
  var lands = [Double]()
  for gap in [0.0, 0.1] {
    var f = rig()
    f.pose.body?.position.y = gap
    for i in 0..<400 {
      let t = Double(i) / 20
      f.pose.state = t < 1 ? .locked : .lost
      if f.fly(t, in: Room(tall: 1.26)).action == .land { lands.append(t); break }
    }
  }
  #expect(lands.count == 2 && lands[1] < lands[0] - 0.1, "\(lands)")
}

/// Three seconds without room, two good ones in the same tight place, and
/// lost again: two seconds are left, not four.
@Test func survivorNoRoomPaysNothingBack() {
  var f = rig(), land: Double?
  for i in 0..<300 where land == nil {
    let t = Double(i) / 20
    f.pose.state = (1..<4).contains(t) || t >= 6 ? .lost : .locked
    if f.fly(t, in: Room(wall: 0.2)).action == .land { land = t }
  }
  #expect(land.map { (7.7...8.4).contains($0) } == true, "\(land ?? -1)")
}

/// A height veto in the middle of a recovery starts its half second again.
@Test func survivorVetoRestartsTheRecovery() {
  var f = rig()
  for i in 0...60 {
    let t = Double(i) / 20
    f.pose.state = (1..<1.1).contains(t) ? .lost : .locked
    f.pose.body?.position.y = (1.4..<1.7).contains(t) ? 0.16 : 0
    let d = f.fly(t, in: Room())
    if t > 1.72 && t < 2.1 { #expect(d.reason == .stale, "\(t)") }
    if t > 2.4 { #expect(d.reason != .stale, "\(t)") }
  }
}
