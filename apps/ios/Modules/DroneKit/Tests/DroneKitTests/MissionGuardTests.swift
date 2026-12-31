import Foundation
import Testing
@testable import DroneKit

private func required<T>(_ value: T?) throws -> T { try #require(value) }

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

// Geometry and exact kinematics fixtures inject synchronous ground truth
// directly. Packet tests and the review attacks use the public calibration.
func synchronousCore(_ profile: DroneProfile = testProfile,
  draft: Mission = testDraft(), controls: MissionControls = testControls) -> FlightGuardCore
{
  let exact = ReadingBounds(latency: 0, pressure: 0, speedBias: 0, scale: 0,
    yawBias: 0, gauge: 0, halfStep: 0, halfAngle: 0, halfPercent: 0)
  var core = FlightGuardCore(profile: profile, controls: controls, readings: exact)
  let preview = core.previewMission(draft, at: 0)!
  #expect(core.confirmByPersonPress(preview, current: draft, using: controls, at: 0) != nil)
  return core
}

@Test func missionPressIsBoundToGuardGeometryClockAndSingleUse() throws {
  let draft = testDraft()
  var a = FlightGuardCore(profile: testProfile, controls: testControls)
  var b = a
  let ticket = try required(a.previewMission(draft, at: 1))
  let stranger = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)
  #expect(b.confirmByPersonPress(ticket, current: draft, using: testControls, at: 2) == nil)
  #expect(a.confirmByPersonPress(ticket, current: draft, using: stranger, at: 2) == nil)
  #expect(a.confirmByPersonPress(ticket, current: testDraft(height: 11), using: testControls, at: 2) == nil)
  #expect(a.confirmByPersonPress(ticket, current: draft, using: testControls, at: 2) == nil)
  let stale = try required(a.previewMission(draft, at: 3))
  #expect(a.confirmByPersonPress(stale, current: draft, using: testControls, at: 64) == nil)
  let moved = try required(a.previewMission(draft, at: 65))
  let change = testDraft(rectangle(x: -10...11))
  #expect(a.confirmByPersonPress(moved, current: change, using: testControls, at: 66) == nil)
  let fresh = try required(a.previewMission(draft, at: 67))
  let mission = try required(a.confirmByPersonPress(fresh, current: draft, using: testControls, at: 68))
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
  var f = Fixture(core: synchronousCore(draft: testDraft(avoid: [wall])))
  f.prime()
  let slow = f.step(0).sticks.forward
  #expect(slow > 0 && slow < 0.5)
  f.pose.velocity = nil // No independent velocity in this controller-only braking test.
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
  var f = Fixture(core: synchronousCore(draft: initial))
  f.prime()
  f.wish.velocity = [1, 0, 0]
  let before = f.step(0).sticks.right
  #expect(before > 0 && before < 0.5)
  let accepted = try required(f.core.mission)
  let addition = accepted.proposingAddition(rectangle("gate", x: -1...2))
  let bad = Mission(scan: addition.scan, mayFly: addition.mayFly, heightLimit: 1000)
  #expect(f.core.previewMission(bad, at: 1.01) == nil)
  let shown = try required(f.core.previewMission(addition, at: 1.02))
  #expect(f.step(0.05).sticks.right == before)
  let widened = try required(f.core.confirmByPersonPress(shown, current: addition,
    using: testControls, at: 1.06))
  #expect(widened.heightLimit == initial.heightLimit && widened.avoid == initial.avoid)
  #expect(f.step(0.1).sticks.right > before)
  #expect(f.core.confirmByPersonPress(shown, current: addition, using: testControls, at: 1.2) == nil)
}

@Test func missionRecoveryBrakesThenIgnoresHostileSteering() {
  var f = Fixture(core: synchronousCore(draft: testDraft(rectangle(x: -1...0.6))))
  f.prime()
  _ = f.step(0)
  f.pose.body?.position.x = 0.5
  f.pose.velocity = nil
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
  var f = Fixture(core: synchronousCore(draft: testDraft(rectangle(x: -1...0.8))))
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

@Test func missionInvalidDraftsAndForgedChangesStayClosed() throws {
  var core = FlightGuardCore(profile: testProfile, controls: testControls)
  let bad: [[SIMD2<Double>]] = [
    [], [[0,0], [1,1]], [[0,0], [1,1], [1,0], [0,1]], [[0,0], [0,0], [1,1]],
    [[0,0], [1,0], [.nan,1]], [[0,0], [0,1], [1,.infinity]],
    Array(repeating: [1,2], count: 514),
  ]
  for points in bad {
    let proposal = AreaProposal(id: "bad", name: "", source: .found, outline: points, error: 0)
    #expect(core.previewMission(testDraft(proposal), at: 0) == nil)
    #expect(core.previewMission(testDraft(avoid: [proposal]), at: 0) == nil)
  }
  for value in [Double.nan, -.infinity, .infinity, -1] {
    #expect(core.previewMission(testDraft(rectangle(error: value)), at: 0) == nil)
    #expect(core.previewMission(testDraft(), at: value) == nil)
  }
  var f = Fixture(core: testCore(draft: testDraft(avoid: [rectangle("line", x: 2...3)])))
  f.prime()
  _ = f.step(0)
  let base = try required(f.core.mission)
  let add = base.proposingAddition(rectangle("more", x: 1...20))
  for changed in [
    Mission(scan: add.scan, mayFly: add.mayFly, heightLimit: add.heightLimit),
    Mission(scan: add.scan, mayFly: add.mayFly, avoid: add.avoid, heightLimit: 11),
    base.proposingAddition(rectangle("yard", x: -20...20)),
    base.proposingAddition(rectangle("line", x: -20...20)),
    base.proposingAddition(rectangle("newParcel", source: .parcel)),
  ] {
    #expect(f.core.previewMission(changed, at: 1.1) == nil)
    #expect(f.core.mission == base)
  }
}

@Test func missionPropertyLineAndIndependentCeilingsSurviveAdditions() throws {
  let controls = MissionControls(aircraftCeiling: 2, legalCeiling: 0.45, tieError: 0.02)
  let draft = testDraft(rectangle(x: -2...0.6, source: .parcel))
  var f = Fixture(core: synchronousCore(draft: draft, controls: controls))
  f.prime()
  f.wish.velocity = [1,0,0]
  let initial = f.step(0).sticks.right
  let base = try required(f.core.mission)
  let more = base.proposingAddition(rectangle("annex", x: -1...10))
  let ticket = try required(f.core.previewMission(more, at: 1.1))
  _ = try required(f.core.confirmByPersonPress(ticket, current: more, using: controls, at: 1.2))
  #expect(f.step(0.3).sticks.right == initial)
  f.wish.velocity = [0,1,0]
  let climb = f.step(0.4).sticks.up
  #expect(climb > 0 && 0.35 * climb + climb * climb / 1.2 + 0.17 < 0.45)
}

private struct Generator {
  var state: UInt64 = 0x72c03d1
  mutating func unit() -> Double {
    state = state &* 6364136223846793005 &+ 1442695040888963407
    return Double(state >> 11) / 9007199254740992
  }
  mutating func signed() -> Double { 2 * unit() - 1 }
}

/// Independent oracle for axis-aligned properties, a thin exclusion spanning the site,
/// and arbitrary yaw. A straight stopping segment attains each axis extremum at an end.
@Test func missionRandomSweepsNeverCrossConfirmedBounds() {
  var rng = Generator()
  var moves = 0, closures = 0
  for i in 0..<1200 {
    let x = rng.signed() * 100, z = rng.signed() * 100
    let half = 0.75 + rng.unit() * 3
    let error = rng.unit() * 0.1, tie = rng.unit() * 0.1
    let wire = z - 0.7 - rng.unit() * 1.2
    let height = 0.55 + rng.unit() * 2
    let bounds = rectangle(x: (x-half)...(x+half), z: (z-half)...(z+half), error: error)
    let strip = rectangle("wire", x: (x-10)...(x+10), z: (wire-0.01)...wire, error: error)
    let draft = testDraft(bounds, avoid: [strip], height: height)
    let controls = MissionControls(aircraftCeiling: 8, legalCeiling: 9, tieError: tie)
    var f = Fixture(core: synchronousCore(draft: draft, controls: controls))
    let yaw = rng.signed() * .pi
    f.pose.body = Pose(position: [x,0,z], rotation: [0,sin(yaw/2),0,cos(yaw/2)])
    f.prime()
    f.space.speed = rng.unit() * 3
    f.pose.error = 0.01 + rng.unit() * 0.02
    f.pose.confidence = 0.51 + 0.49 * rng.unit()
    f.wish = .init(phase: i % 2 == 0 ? .goHome : .explore,
      velocity: SIMD3(rng.signed(), rng.signed(), rng.signed()) * 5, turn: rng.signed() * 0.1)
    switch i % 12 {
    case 0: f.pose.body?.position.x = .nan
    case 1: f.wish.velocity.y = .infinity
    case 2: f.pose.body?.rotation.w = .nan
    case 3: f.pose.time = .infinity
    case 4: f.wish.turn = .nan
    case 5: f.space.speed = .infinity
    case 6: f.telemetry.velocity = [0,0,-10]
    default: break
    }
    let d = f.step(0, at: i % 12 == 3 ? .infinity : 0)
    if i % 12 < 7 {
      #expect(d.sticks == .neutral)
      closures += 1
      continue
    }
    let s = d.sticks
    let velocity = SIMD3(cos(yaw)*s.right - sin(yaw)*s.forward, s.up,
      -sin(yaw)*s.right - cos(yaw)*s.forward)
    let v = sqrt((velocity * velocity).sum())
    if v == 0 { continue }
    moves += 1
    let stop = velocity * (0.35 + v / 1.2)
    let margin = 0.08 + 2 * f.pose.error + tie
    let radius = hypot(0.1, 0.1) + error + margin
    #expect(v <= 1.5 * f.pose.confidence)
    #expect(abs(stop.x) + radius < half && abs(stop.z) + radius < half)
    #expect(z + stop.z - radius > wire)
    #expect(stop.y + 0.05 + margin < height)
  }
  #expect(moves > 300 && closures == 700)
}

@Test func missionInvalidPressCannotBeResurrectedAfterFreshTelemetry() throws {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  let base = try required(f.core.mission)
  let draft = base.proposingAddition(rectangle("more", x: -15...15))
  let shown = try required(f.core.previewMission(draft, at: 1.05))
  #expect(f.core.confirmByPersonPress(shown, current: draft, using: testControls, at: 1.6) == nil)
  _ = f.step(0.65)
  #expect(f.core.confirmByPersonPress(shown, current: draft, using: testControls, at: 1.7) == nil)
  #expect(f.core.mission == base)
}

@Test func missionNearlyUnitOrientationCannotAmplifyMotion() {
  var f = Fixture()
  f.pose.body?.rotation = [0, (1.000009).squareRoot(), 0, 0]
  f.prime()
  let sticks = f.step(0).sticks
  #expect(sticks.forward < 0 && sticks.forward >= -0.5)
}

@Test func expiredApprovalNeedsAnotherLiveGroundPress() throws {
  var f = Fixture()
  let draft = testDraft()
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
    height: 0, velocity: .zero, attitude: .zero)
  _ = f.step(60)
  #expect(f.core.previewMission(draft, at: 60) == nil)
  #expect(f.core.previewMission(draft, at: 61) == nil) // no recent ground observation
  #expect(f.step(61, .takeOff).action == .none)
  let ticket = try required(f.core.previewMission(draft, at: 61))
  #expect(f.core.confirmByPersonPress(ticket, current: testDraft(height: 11),
    using: testControls, at: 61.01) == nil)
  #expect(f.core.confirmByPersonPress(ticket, current: draft, using: testControls, at: 61.02) == nil)
  let shown = try required(f.core.previewMission(draft, at: 61.03))
  var stale = f
  #expect(stale.core.confirmByPersonPress(shown, current: draft, using: testControls, at: 62) == nil)
  let renewed = try required(f.core.confirmByPersonPress(shown, current: draft, using: testControls, at: 61.1))
  #expect(renewed.mayFly.first?.confirmedAt == 61.1)
  #expect(f.core.confirmByPersonPress(shown, current: draft, using: testControls, at: 61.2) == nil)
  #expect(f.step(61.3, .takeOff).action == .takeOff)
  f.telemetry.flight = .flying
  f.telemetry.motorsOn = true
  _ = f.step(62)
  #expect(f.core.previewMission(draft, at: 122) == nil)
}
