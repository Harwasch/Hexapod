import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private let launch = Point(0, 0.06, 0)
private let spinArea = AreaProposal(
  id: "room", name: "Room", source: .spin,
  outline: [[-3, -3], [3, -3], [3, 3], [-3, 3]], error: 0.1)

private func room(_ area: Area, avoid: [Area] = []) -> RoomTour? {
  let mission = Mission(scan: [area], mayFly: [area], avoid: avoid, heightLimit: 2.8)
  return RoomTour(mission: mission, profile: SimulatedWorld.profile, launch: launch, roof: true)
}

struct RoomTourTests {
  @Test func roomNeedsConfirmationAndEveryBendStaysInsideIt() throws {
    #expect(room(Area(spinArea)) == nil)
    let strip = AreaProposal(
      id: "strip", name: "Avoid", source: .drawn,
      outline: [[0.5, -3], [1, -3], [1, 1], [0.5, 1]], error: 0)
    let area = try #require(spinArea.confirmedByPersonPress(shown: spinArea, at: 1))
    let avoid = try #require(strip.confirmedByPersonPress(shown: strip, at: 1))
    let planner = try #require(room(area, avoid: [avoid]))
    let volume = Volume(
      space: ScanSpace(
        outline: area.outline, floor: 0, ceiling: 2.8,
        throughDoorways: true), launch: launch)
    let plan = try #require(planner.plan(RoomSketch(), map: volume))
    #expect(plan.views.contains { $0.position.x > 1 })
    #expect(plan.views.contains { $0.pitch > 0 })
    #expect(plan.views.contains { $0.pitch < 0 })
    #expect(plan.path.first == planner.home)
    #expect(plan.path.last == planner.home)
    for (a, b) in zip(plan.path, plan.path.dropFirst()) {
      #expect(planner.mission.allows(from: a, to: b, halfExtents: planner.hull))
    }
    #expect(volume.state(Key(planner.home)) == .unknown)
    #expect(plan.metres > 0 && plan.seconds > plan.metres)
  }

  @Test func aTurnCannotCompleteAPatchAndAnOccludedPatchEarnsNothing() throws {
    let area = try #require(spinArea.confirmedByPersonPress(shown: spinArea, at: 1))
    let planner = try #require(room(area))
    let patch = RoomPatch(centre: [0, 1, -2], normal: [0, 0, 1], area: 1)
    let one = planner.solve(
      [patch], clear: { _, p in p == planner.home }, visible: { _, _ in true })
    #expect(one?.pairedArea == 0)
    let hidden = planner.solve([patch], clear: { _, _ in true }, visible: { _, _ in false })
    #expect(hidden?.views.isEmpty == true)
    let two = try #require(
      planner.solve([patch], clear: { _, _ in true }, visible: { _, _ in true }))
    #expect(two.pairedArea == 1)
    #expect(two.views.count == 2)
    let rays = two.views.map { $0.position - patch.centre }
    #expect((rays[0] * rays[1]).sum() <= cos(.pi / 12) * rays[0].length * rays[1].length)
  }

  @Test func growingMapChangesHintsWithoutChangingFreeAir() throws {
    let world = SimulatedWorld(home: 1, seed: 3)
    let area = try #require(spinArea.confirmedByPersonPress(shown: spinArea, at: 1))
    let planner = try #require(room(area))
    var sketch = RoomSketch()
    var survey = Survey(volume: Volume(space: world.space, launch: launch))
    var depth = world.depth(camera: SimulatedWorld.pose(at: planner.home, yaw: .pi / 2), time: 1)
    depth.positionBound = 0.04
    survey.observe(depth)
    sketch.observe(depth)
    #expect(!sketch.patches(in: survey.volume).isEmpty)
    let before = try #require(planner.plan(sketch, map: survey.volume))
    let stop = try #require(before.views.first { $0.position != planner.home })
    var changed = survey.volume
    changed.mark(Key(stop.position), solid: true)
    let after = try #require(planner.plan(sketch, map: changed))
    #expect(!after.views.contains { $0.position == stop.position })
    #expect(changed.state(Key(stop.position)) == .solid)
  }
}
