import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import Sortie

struct RouteTraceTests {
  private let h = P(repeating: 0.03)
  private let a = Key(0, 7, 0)
  private let b = Key(4, 7, 0)

  private func corridor() -> Volume {
    let space = ScanSpace(
      outline: [[-2, -2], [2, -2], [2, 2], [-2, 2]], floor: 0, ceiling: 3, throughDoorways: false)
    var map = Volume(space: space, launch: .zero)
    for x in a.x...b.x { map.mark(Key(x, 7, 0), solid: false) }
    return map
  }

  @Test func reportsFirstFailedPrismEvenWhenDestinationFits() {
    var map = corridor()
    let middle = Key(2, 7, 0)
    map.mark(middle, solid: true)
    let leg = RouteTrace.Leg(a.centre, b.centre, h, map: map)
    #expect(leg.endpoint)
    #expect(!leg.clear)
    #expect(leg.travel > 0)
    #expect(leg.closed == [middle])
    #expect(leg.below.isEmpty)
  }

  @Test func stationaryEndpointAndLeavingItsColumnDiffer() {
    var map = corridor()
    let below = Key(0, 3, 0)
    map.mark(below, solid: true)
    let search = RouteTrace.Search(a.centre, b.centre, h, [b.centre], [], map)
    #expect(!search.here.clear)
    #expect(search.here.below == [below])
    #expect(search.here.closed.isEmpty)
    #expect(search.direct.clear)
    #expect(search.route.count == 1)
    #expect(search.route.first?.clear == true)
  }

  @Test func preservesUnknownsAndIndependentRanges() throws {
    let lens = Lens(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true)
    var d = DepthView(
      time: 1.5, width: 2, height: 1, metres: [0, 0.32], lens: lens,
      camera: Pose(position: a.centre, rotation: [0, 0, 0, 1]), relativeError: 0.04)
    d.positionBound = 0.12
    d.clearRanges = ClearRanges(metres: [1, 0], confidence: [0.94, 0])
    let entry = RouteTrace.Reading(d, tick: 31, index: 8)
    let data = try JSONEncoder().encode(entry)
    let saved = try JSONDecoder().decode(RouteTrace.Reading.self, from: data)
    #expect(saved.metres == d.metres)
    #expect(saved.ranges == d.clearRanges?.metres)
    #expect(saved.confidence == d.clearRanges?.confidence)
    #expect(saved.bound == d.positionBound)
    #expect(saved.camera == d.camera)
    #expect(saved.i == 31 && saved.index == 8)
  }
}
