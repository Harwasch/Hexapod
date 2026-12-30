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

func testCore(_ profile: DroneProfile = testProfile, outdoors: Bool = false,
  draft: Mission = testDraft(), controls: MissionControls = testControls) -> FlightGuardCore
{
  var core = FlightGuardCore(profile: profile, outdoors: outdoors, controls: controls)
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
