import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

struct RoomFlightTests {
  let profile = SimulatedWorld.profile
  let world = SimulatedWorld(home: 3, seed: 3)

  func makePlan() throws -> RoomTour {
    let a = AreaProposal(
      id: "near", name: "Near", source: .drawn,
      outline:
        world.space.outline.map { [$0.x, max($0.y, world.doorway!.z)] }, error: 0.1)
    let room = try #require(a.confirmedByPersonPress(shown: a, at: 1))
    let m = Mission(scan: [room], mayFly: [room], heightLimit: world.space.ceiling)
    return try #require(
      RoomTour(mission: m, profile: profile, launch: world.launch.position, roof: true))
  }

  @Test func spendOnlySpareTimeOnDetail() throws {
    let planner = try makePlan()
    let map = Volume(space: world.space, launch: world.launch.position)
    let first = try #require(planner.plan(RoomSketch(), map: map))
    let loops = planner.passes(RoomSketch(), map: map, seconds: 540)
    #expect(loops.count > 1)
    #expect(loops.first?.path == first.path)
    #expect(loops.reduce(0) { $0 + $1.seconds } <= 540)
    #expect(planner.passes(RoomSketch(), map: map, seconds: first.seconds).count == 1)
    for loop in loops {
      #expect(loop.path.first == planner.home && loop.path.last == planner.home)
    }
  }

  @Test func onePixelCombinesRotationAndTranslation() {
    let limit = PicturePrice(focal: 2112, exposure: 1.0 / 120)
    #expect(limit.smear(depth: 1, lateral: 0.06, angular: 0) > 1)
    #expect(limit.smear(depth: 2, lateral: 0.06, angular: 0) < 1)
    #expect(limit.smear(depth: 2, lateral: 0.06, angular: 0.03) > 1)
  }

  @Test func aReturnCutOrMissingLandmarksVetoTheWholeLeg() throws {
    let planner = try makePlan()
    var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
    let a = planner.home
    let b = a + Point(0.64, 0, 0)
    let h = Point(repeating: 0.21)
    let view = RoomView(node: 0, position: b, yaw: 0, pitch: 0)
    for x: Int32 in -4...9 {
      for y: Int32 in 1...13 {
        for z: Int32 in -5...5 { survey.volume.mark(Key(x, y, z), solid: false) }
      }
    }
    #expect(RoomFlight.reversible(a, b, home: a, map: survey.volume, box: h))
    #expect(
      !RoomFlight.supports(
        view, from: a, yaw: 0, pitch: 0, field: survey.landmarks, lens: profile.lens))
    survey.volume.mark(Key(a), solid: true)
    #expect(!RoomFlight.reversible(b, b, home: a, map: survey.volume, box: h))
    #expect(!RoomFlight.reversible(a, b, home: a, map: survey.volume, box: h))
  }

  @Test func anUncertainPictureCannotBuyASecondLook() {
    #expect(!RoomFlight.independent([0.5, 0, 0], bound: 0.08, previous: []))
    #expect(!RoomFlight.independent([0.2, 0, 0], bound: 0.04, previous: [(.zero, 0.04)]))
    #expect(RoomFlight.independent([0.5, 0, 0], bound: 0.04, previous: [(.zero, 0.04)]))
  }
}
