import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func down(_ p: Point, time: Double, relative: Double, bound: Double) -> DepthView {
  var d = DepthView(
    time: time, width: 1, height: 1, metres: [Float(p.y)], lens: SimulatedWorld.lens,
    camera: SimulatedWorld.pose(at: p, yaw: 0, pitch: -.pi / 2), relativeError: relative)
  d.positionBound = bound
  return d
}

@Test func poorRangeCannotCloseAnUnrelatedStationOrOpenItsOwnFloor() {
  let world = SimulatedWorld(home: 1, seed: 2)
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let a = Point(0.08, 1.26, 0.08)
  let b = a + Point(1, 0, 0)
  survey.observe(down(a, time: 0, relative: 0.008, bound: 0), spin: true)
  survey.observe(down(b, time: 1, relative: 0.1091, bound: 0.1322))
  #expect(survey.volume.stationError(at: a, currentBound: 0.09) <= 0.32)
  #expect(survey.volume.stationError(at: b, currentBound: 0.09) > 0.32)
  #expect(survey.volume.stationError(at: a, currentBound: 0.4) > 0.32)
  #expect(survey.volume.stationError(at: a, currentBound: .nan).isInfinite)
  #expect(survey.volume.stationError(at: a + Point(2, 0, 0), currentBound: 0).isInfinite)
  let floor = Key(Point(b.x, 0, b.z))
  #expect(survey.volume.state(floor) == .solid)
  survey.observe(down(b, time: 2, relative: 0.02, bound: 0.03))
  #expect(survey.volume.stationError(at: b, currentBound: 0.09) <= 0.32)
  #expect(survey.volume.state(floor) == .solid)
  survey.observe(down(a, time: 1, relative: 0.001, bound: 0))
  #expect(survey.last == 2)
}

@Test func homeTwoStillHasStationsAfterNoisyStereo() throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  let scan = world.spinScan(rgb: false, extended: true)
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  for k in scan.keyframes { survey.observe(k.depth, spin: true) }
  try survey.volume.mesh(scan)
  survey.volume.ground = false
  let p = Point(0, 1.26, 0)
  survey.observe(down(Point(0.72, 1.26, 0.08), time: 1, relative: 0.1091, bound: 0.1322))
  let routes = Routes(map: survey.volume, box: Point(0.62, 0.49, 0.62), from: p, home: p)
  let next = try #require(
    routes.best(survey: survey, visited: [p], returnPath: [p], infill: true, currentBound: 0.09))
  #expect(!routes.path(to: next.position).isEmpty)
}

@Test func padArrivalDoesNotDependOnAnObsoleteCruiseHeight() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let p = Point(0.0085, 1.579, 0.0674)
  let home = Point(0, 1.26, 0)
  let box = Point(0.4, 0.22, 0.4)
  #expect(map.padApproach(from: p, home: home, box: box) == nil)
  for x: Int32 in -5...5 {
    for z: Int32 in -5...5 {
      map.pad.insert(Key(x, 0, z))
      for y: Int32 in 8...13 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(!map.clear(p, home, box))
  let above = Point(0, p.y, 0)
  #expect(map.padApproach(from: p, home: home, box: box) == above)
  #expect(map.landingShaft(at: p, halfExtents: box) == .unknown)
  map.mark(Key(Point(0.08, 0.45, 0.08)), solid: true)
  #expect(!map.fits(p, box))
  #expect(map.padApproach(from: p, home: home, box: box) == p)
  #expect(!map.clear(p, above, box))
  #expect(map.landingShaft(at: p, halfExtents: box) != .clear(surfaceHeight: 0, seenAt: 0))
  #expect(map.padApproach(from: p + Point(0.16, 0, 0), home: home, box: box) == nil)
  map.mark(Key(above), solid: true)
  #expect(map.padApproach(from: p, home: home, box: box) == nil)
}

@Test func broadCaptureKeepsTheObstacleButEarnsNoPhotoOrLandingSupport() {
  let world = SimulatedWorld()
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let p = Point(0.08, 1.26, 0.08)
  let floor = Key(Point(p.x, 0, p.z))
  survey.observe(down(p, time: 1, relative: 0.01, bound: 0.30))
  #expect(survey.requested == 0)
  #expect(survey.volume.support[floor.column] == nil)
  #expect(survey.volume.state(floor) == .solid)
}
