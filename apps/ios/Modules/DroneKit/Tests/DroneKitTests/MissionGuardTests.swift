import Foundation
import Testing
@testable import DroneKit

func rectangle(_ id: String = "yard", x: ClosedRange<Double> = -10...10,
  z: ClosedRange<Double> = -10...10, error: Double = 0,
  source: AreaProposal.Source = .drawn) -> AreaProposal
{
  let a = x.lowerBound, b = x.upperBound, c = z.lowerBound, d = z.upperBound
  return AreaProposal(id: id, name: id, source: source,
    outline: [[a, c], [b, c], [b, d], [a, d]], error: error)
}

func testDraft(_ area: AreaProposal = rectangle(), avoid: [AreaProposal] = [],
  height: Double = 10) -> Mission
{
  Mission(scan: [Area(area)], mayFly: [Area(area)], avoid: avoid.map(Area.init), heightLimit: height)
}

let testControls = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)

func testCore(_ profile: DroneProfile = testProfile,
  draft: Mission = testDraft(), controls: MissionControls = testControls) -> FlightGuardCore
{
  var core = FlightGuardCore(profile: profile, controls: controls)
  let preview = core.previewMission(draft, at: 0)!
  #expect(core.confirmByPersonPress(preview, current: draft, using: controls, at: 0) != nil)
  return core
}

@Test func missionPressIsBoundToGuardGeometryClockAndSingleUse() throws {
  let draft = testDraft()
  var a = FlightGuardCore(profile: testProfile, controls: testControls)
  var b = a
  let ticket = try #require(a.previewMission(draft, at: 1))
  let stranger = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)
  #expect(b.confirmByPersonPress(ticket, current: draft, using: testControls, at: 2) == nil)
  #expect(a.confirmByPersonPress(ticket, current: draft, using: stranger, at: 2) == nil)
  #expect(a.confirmByPersonPress(ticket, current: testDraft(height: 11), using: testControls, at: 2) == nil)
  #expect(a.confirmByPersonPress(ticket, current: draft, using: testControls, at: 2) == nil)
  let stale = try #require(a.previewMission(draft, at: 3))
  #expect(a.confirmByPersonPress(stale, current: draft, using: testControls, at: 64) == nil)
  let moved = try #require(a.previewMission(draft, at: 65))
  let change = testDraft(rectangle(x: -10...11))
  #expect(a.confirmByPersonPress(moved, current: change, using: testControls, at: 66) == nil)
  let fresh = try #require(a.previewMission(draft, at: 67))
  let mission = try #require(a.confirmByPersonPress(fresh, current: draft, using: testControls, at: 68))
  #expect(a.confirmByPersonPress(fresh, current: draft, using: testControls, at: 69) == nil)
  let replay = try JSONDecoder().decode(Mission.self, from: JSONEncoder().encode(mission))
  #expect(b.previewMission(replay, at: 69) == nil)
  #expect(b.mission == nil)
}

@Test func missionIsRequiredEvenWithPerfectLockAndFreeSpace() {
  for core in [FlightGuardCore(profile: testProfile), testCore()] {
    var f = Fixture(core: core)
    f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false,
      batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
    let time: Double = core.mission == nil ? 0 : 61
    _ = f.step(time)
    #expect(f.step(time + 0.3, .takeOff).reason == .locked)
  }
}

@Test func missionBoundaryClosesLaunchBrakingTurnsAndDiversions() {
  for draft in [
    testDraft(height: 1.35),
    testDraft(rectangle(x: -0.25...1)),
    testDraft(avoid: [rectangle("line", z: 0.2...0.5)]),
    testDraft(rectangle(error: 10)),
  ] {
    var f = Fixture(core: testCore(draft: draft))
    f.prime(launch: false)
    f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false,
      batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
    #expect(f.step(0, .takeOff).action == .none)
  }
  let wall = rectangle("wire", z: -0.8 ... -0.7, error: 0.1)
  var f = Fixture(core: testCore(draft: testDraft(avoid: [wall])))
  f.prime()
  let slow = f.step(0).sticks.forward
  #expect(slow > 0 && slow < 0.5)
  f.telemetry.velocity = [0, 0, -0.5]
  f.wish.phase = .turn
  f.wish.turn = 0.05
  #expect(f.step(0.1).sticks == .neutral)
  f.telemetry.velocity = .zero
  f.space.spot = [0, 0, -1.5]
  f.space.shaft = .blocked
  let denied = f.step(0.2, .land)
  #expect(denied.sticks == .neutral && denied.needsHelp)
  f.space.shaft = nil
  #expect(f.step(0.3, .stop).action == .land)
}

@Test func missionSpeedUsesLocalEvidenceAndStoppingRange() {
  var f = Fixture()
  f.prime()
  for speed in [Double.nan, .infinity, -1, 0, 0.1, 0.5, 1.5, 50] {
    var g = f
    g.space.speed = speed
    let v = g.step(0).sticks.forward
    if !speed.isFinite || speed <= 0 { #expect(v == 0) }
    else { #expect(v > 0 && v <= min(1, speed)) }
  }
  f.space.speed = 1.5
  f.space.distance = 0.1
  let v = f.step(0).sticks.forward
  #expect(v > 0 && 0.35 * v + v * v / 1.2 <= 0.1)
}

@Test func missionOnlyAnAdditivePressCanWidenTravel() throws {
  let initial = testDraft(rectangle(x: -2...0.55))
  var f = Fixture(core: testCore(draft: initial))
  f.prime()
  f.wish.velocity = [1, 0, 0]
  let before = f.step(0).sticks.right
  #expect(before > 0 && before < 0.5)
  let accepted = try #require(f.core.mission)
  let addition = accepted.proposingAddition(rectangle("gate", x: -1...2))
  let bad = Mission(scan: addition.scan, mayFly: addition.mayFly, heightLimit: 1000)
  #expect(f.core.previewMission(bad, at: 1.01) == nil)
  let shown = try #require(f.core.previewMission(addition, at: 1.02))
  #expect(f.step(0.05).sticks.right == before)
  let widened = try #require(f.core.confirmByPersonPress(shown, current: addition,
    using: testControls, at: 1.06))
  #expect(widened.heightLimit == initial.heightLimit && widened.avoid == initial.avoid)
  #expect(f.step(0.1).sticks.right > before)
  #expect(f.core.confirmByPersonPress(shown, current: addition, using: testControls, at: 1.2) == nil)
}

@Test func missionRecoveryBrakesThenIgnoresHostileSteering() {
  var f = Fixture(core: testCore(draft: testDraft(rectangle(x: -1...0.6))))
  f.prime()
  _ = f.step(0)
  f.pose.body?.position.x = 0.5
  f.telemetry.velocity = [0.4, 0, 0]
  f.wish = .init(phase: .goHome, velocity: [1, 1, 1], turn: 1)
  #expect(f.step(0.4).sticks == .neutral)
  #expect(f.step(0.5).sticks == .neutral)
  f.telemetry.velocity = .zero
  var noPath = f
  noPath.space.distance = 0.01
  #expect(noPath.step(0.6).action == .land)
  let d = f.step(0.6)
  #expect(d.reason == .recovering && d.sticks.right < 0 && d.sticks.right >= -0.25)
  #expect(d.sticks.forward == 0 && d.sticks.up == 0 && d.sticks.turn == 0)
  #expect(f.step(0.7, .stop).action == .land)
}

@Test func missionWithdrawalAndTieChangesNeverWidenTheFence() {
  var f = Fixture(core: testCore(draft: testDraft(rectangle(x: -1...0.8))))
  f.prime()
  f.wish.velocity = [1, 0, 0]
  let initial = f.step(0).sticks.right
  f.core.tightenTie(error: 0.1, displacement: 0.1)
  let limited = f.step(0.1).sticks.right
  #expect(limited > 0 && limited < initial)
  f.core.tightenTie(error: 0, displacement: 0)
  #expect(f.step(0.2).sticks.right == limited)
  var lost = f
  lost.core.tightenTie(error: .nan, displacement: 0)
  #expect(lost.step(0.3).sticks == .neutral)
  #expect(lost.step(0.4).action == .land)
  f.core.withdrawArea("yard")
  #expect(f.step(0.3).sticks == .neutral)
  #expect(f.step(0.4).action == .land)
}

@Test func missionNeverObstructsStopOrLandingOutside() {
  for cmd: FlightGuardCore.OperatorCommand in [.stop, .land] {
    var f = Fixture()
    f.prime()
    _ = f.step(0)
    f.core.withdrawArea("yard")
    let d = f.step(0.1, cmd)
    #expect(d.action == .land && d.sticks == .neutral)
  }
}
