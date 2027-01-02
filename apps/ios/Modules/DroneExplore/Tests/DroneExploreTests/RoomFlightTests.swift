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
    #expect(!RoomFlight.independent([0.2, 0, 0], bound: 0.04, previous: [([0, 0, 1], 0.04)]))
    #expect(RoomFlight.independent([0.5, 0, 0], bound: 0.04, previous: [([0, 0, 1], 0.04)]))
  }
}

extension RoomFlightTests {
  @Test func slopeUsesThePadAndRejectsFurniture() throws {
    var points = [Point]()
    for x in -5...5 {
      for z in -5...5 {
        points.append([Double(x), 0.03 * Double(x) - 0.01 * Double(z), Double(z)])
      }
    }
    points += points.prefix(45).map { $0 + Point(0, 1, 0) }
    let slope = RoomGround(pad: .zero, samples: points)
    #expect(abs(slope.height([10, 0, -10]) - 0.4) < 1e-6)
    let site = SimulatedWorld(site: .property)
    let a = AreaProposal(
      id: "a", name: "a", source: .drawn, outline: site.space.outline, error: 0.1)
    let area = try #require(a.confirmedByPersonPress(shown: a, at: 1))
    let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.space.ceiling)
    let planner = try #require(
      RoomTour(mission: mission, profile: profile, launch: site.launch.position, roof: false))
    let map = Volume(space: site.space, launch: site.launch.position)
    let loop = try #require(planner.overview(RoomSketch(), map: map, seconds: 540))
    #expect(loop.seconds <= 540 && loop.path.last == planner.home)
    #expect(loop.views.count > 2)
    #expect(planner.overview(RoomSketch(), map: map, seconds: 1) == nil)
  }
}

extension RoomFlightTests {
  @Test func groupedCoverageSpendsThreeBaselinesBeforeInfill() throws {
    let tour = try makePlan()
    let map = Volume(space: world.space, launch: world.launch.position)
    let route = try #require(tour.plan(RoomSketch(), map: map))
    let groups = tour.groups(route.views, allowed: { $0.x <= 0 })
    #expect(groups.count == 3)
    #expect(Set(groups.map(\.position)).count == 3)
    for group in groups {
      #expect(group.position.x <= 0)
      let aims = group.sweep(start: 0, pitch: 0)
      #expect(
        aims.allSatisfy { $0.position == group.position && profile.gimbalRange.contains($0.pitch) })
      #expect(aims.contains { $0.pitch > 0 } && aims.contains { $0.pitch < 0 })
    }
    #expect(tour.groups(route.views, allowed: { _ in false }).isEmpty)
  }
}

extension RoomFlightTests {
  @Test func aimAtTheFirstMissingCornerInsteadOfTheDestination() throws {
    let planner = try makePlan()
    var map = Volume(space: world.space, launch: world.launch.position)
    let p = planner.home
    let missing = Key(p + Point(0.48, 0.15, 0.16))
    for x: Int32 in -3...11 {
      for y: Int32 in 4...10 {
        for z: Int32 in -3...3 {
          let k = Key(x, y, z)
          if k != missing { map.mark(k, solid: false) }
        }
      }
    }
    let q = p + Point(1.25, 0, 0)
    #expect(RoomFlight.missing(p, q, box: Point(repeating: 0.18), map: map) == missing.centre)
    #expect(map.state(missing) == .unknown)
  }
}

extension RoomFlightTests {
  @Test func detailRepairsVerticalAndOverheadPairs() throws {
    let plan = try makePlan()
    for (point, normal, pitch) in [
      (Point(0, 0, -2), Point(0, 0, 1), 0.0),
      (Point(0, 1, -1), Point(0, -1, 0), Double.pi / 4),
    ] {
      let patch = RoomPatch(centre: point, normal: normal, area: 1)
      let a = RoomView(node: 0, position: .zero, yaw: 0, pitch: pitch, hits: [0])
      let b = RoomView(node: 1, position: Point(0.85, 0, 0), yaw: 0, pitch: pitch, hits: [0])
      func selected(_ views: [RoomView], _ earlier: [RoomView], visible: Bool = true) -> [Int] {
        plan.surfaceViews(views, [patch], after: earlier) { _, _ in visible }.map(\.node)
      }
      #expect(selected([a, b], [a]) == [1])
      #expect(selected([a, b], [a, b]).isEmpty)
      #expect(selected([b], [a], visible: false).isEmpty)
      #expect(selected([a], [a]).isEmpty)
      #expect(selected([a, b], []).count == 2)
    }
  }
}

extension RoomFlightTests {
  @Test func detailRetainsCloseWorkAfterSurfaceIsPaired() throws {
    let plan = try makePlan()
    let floor = RoomPatch(centre: .zero, normal: Point(0, 1, 0), area: 1)
    func camera(_ i: Int, _ x: Double, _ y: Double) -> RoomView {
      RoomView(node: i, position: Point(x, y, 2), yaw: 0, pitch: -atan2(y, 2), hits: [0])
    }
    let distant = [camera(0, -0.8, 0.55), camera(1, 0.8, 0.55)]
    let close = [camera(2, -0.8, 1.7), camera(3, 0.8, 1.7)]
    #expect(plan.surfaceViews(close, [floor], after: distant) { _, _ in true }.count == 2)
    #expect(plan.surfaceViews(close, [floor], after: close) { _, _ in true }.isEmpty)
  }
}

extension RoomFlightTests {
  @Test func detailUsesShorterBaselinesWhenTheGridIsOutsideTheProvedPart() throws {
    let plan = try makePlan()
    let map = Volume(space: world.space, launch: world.launch.position)
    let views = RoomPass.walls(home: plan.home)
    let short = try #require(
      plan.plan(
        RoomSketch(), map: map, detailAfter: views, surfaceDetail: true,
        station: { ($0 - plan.home).length < 0.75 }))
    #expect(short.views.contains { ($0.position - plan.home).length > 0.2 })
    #expect(short.views.allSatisfy { ($0.position - plan.home).length < 0.75 })
  }
}
