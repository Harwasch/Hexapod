import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func sample(_ time: Double, x: Double, z: Float, possible: Float = 0) -> DepthView {
  let pose = SimulatedWorld.pose(at: Point(x, 1.08, 0.08), yaw: 0)
  var d = DepthView(time: time, width: 1, height: 1, metres: [z], lens: SimulatedWorld.lens,
    camera: pose, relativeError: 0)
  d.positionBound = 0
  d.possibleObstacles = [possible]
  return d
}

private func room() -> Survey {
  let world = SimulatedWorld()
  return Survey(volume: Volume(space: world.space, launch: world.launch.position))
}

@Test func grazingStereoRayCannotClearLeg() {
  var s = room()
  let leg = Key(Point(0.08, 1.04, -0.88))
  s.observe(sample(1, x: 0.001, z: 3))
  #expect(s.volume.state(leg) == .unknown)
}

@Test func unconfirmedReturnVetoesTravelWithoutASolidVote() {
  var s = room()
  let k = Key(Point(0.08, 1.08, -0.88))
  s.observe(sample(1, x: 0.08, z: 0, possible: 0.96))
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -0.40))) == .unknown)
  s.observe(sample(2, x: 0.08, z: 3))
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -1.52))) == .unknown)
  var old = room()
  old.volume.mark(k, solid: false)
  #expect(old.volume.state(k) == .free)
  old.observe(sample(2, x: 0.08, z: 0, possible: 0.96))
  old.observe(sample(3, x: 0.08, z: 0, possible: 0.96))
  #expect(old.volume.state(k) == .unknown)
  #expect(!old.volume.open(k, lifting: false))
  var other = sample(4, x: 0.08, z: 0, possible: 1.20)
  other.camera.position.z += 0.24
  old.observe(other)
  #expect(old.volume.state(k) == .solid)
}

@Test func evenARegisteredSweepCannotProveACellWithOneCentralSample() {
  var s = room()
  let key = Key(Point(0.08, 1.04, -0.88))
  var ray = sample(1, x: 0.02, z: 3)
  ray.possibleObstacles = nil
  ray.camera.position.y = 1.04
  s.observe(ray, spin: true)
  #expect(s.volume.state(key) == .unknown)
  ray.camera.position.x = 0.08
  s.observe(ray, spin: true)
  #expect(s.volume.state(key) == .unknown)
}

@Test func pointRaysCannotProveAWholeWarningFootprint() {
  var s = room()
  let k = Key(Point(0.08, 1.08, -0.88))
  s.observe(sample(1, x: 0.08, z: 0, possible: 0.96))
  s.observe(sample(100, x: 0.08, z: 3))
  #expect(s.possible[k] != nil)
  var ray = sample(101, x: 0.14, z: 3)
  ray.camera.position.z += 0.24
  s.observe(ray)  // Skims the same cell.
  #expect(s.possible[k] != nil)
  ray.camera.position.x = 0.08
  ray.time += 1
  ray.positionBound = 0.09
  s.observe(ray)
  #expect(s.possible[k] != nil)
  ray.positionBound = 0
  ray.time += 1
  ray.relativeError = 0.14
  s.observe(ray)
  #expect(s.possible[k] != nil)
  ray.time += 1
  ray.relativeError = 0.08
  s.observe(ray)
  #expect(s.possible[k] != nil)
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -1.52))) == .unknown)
  ray.time += 1
  s.observe(ray)
  #expect(s.volume.state(k) == .unknown)
}

@Test func unrelatedEdgesInOneCellCannotConfirmEachOther() {
  var s = room()
  let k = Key(Point(0.08, 1.08, -0.88))
  s.observe(sample(1, x: 0.04, z: 0, possible: 0.96))
  var other = sample(2, x: 0.12, z: 0, possible: 1.20)
  other.camera.position.z += 0.24
  s.observe(other)
  #expect(s.possible[k] != nil)
  #expect(s.volume.state(k) == .unknown)
}

@Test func triangulationMustLandInTheSuspectCell() {
  let k = Key(Point(0.08, 1.08, -0.88))
  for x in [0.08, 0.14] {
    var s = room()
    s.observe(sample(1, x: 0.08, z: 0, possible: 0.96))
    // The second camera is 24 cm to the right. Both endpoints fall in
    // the same cell, but the second pair crosses well behind it.
    var other = sample(2, x: 0.32, z: 0, possible: 1.02)
    other.camera = SimulatedWorld.pose(
      at: other.camera.position, yaw: atan((x - 0.32) / 0.96))
    s.observe(other)
    if x == 0.08 {
      #expect(s.volume.state(k) == .solid)
    } else {
      #expect(s.volume.state(k) == .unknown)
      #expect(s.possible[k] != nil)
    }
  }
}

@Test func aRayBesideAThinObjectCannotDismissItsWarning() {
  let centre = Point(0.08, 1.04, -0.88)
  let key = Key(centre)
  // 35 mm leg, 20 mm pole, 8 mm cord, 12 mm shelf edge. Test the
  // lateral offsets at which a background return really can pass.
  for (radius, axis) in [(0.0175, 0), (0.010, 0), (0.004, 0), (0.006, 1)] {
    for mm in -100...100 {
      let offset = Double(mm) / 1000
      guard abs(offset) > radius else { continue }
      for (bound, shift, jump) in [
        (0.0, 0.0, 0.0), (0.05, 0.03, 0.0), (0.12, 0.10, 0.0), (0.12, 0.0, 0.10),
      ] {
        var s = room()
        var hint = sample(1, x: 0.08, z: 0, possible: 1.88)
        hint.camera.position = centre + Point(0, 0, 1.88)
        hint.camera.position[axis] += jump
        hint.positionBound = bound
        s.observe(hint)
        var ray = sample(11, x: 0.08, z: 2.59)
        ray.camera.position = centre + Point(0, 0, 1.28)
        ray.camera.position[axis] += offset - shift
        ray.positionBound = bound
        ray.relativeError = 0.05
        s.observe(ray)
        ray.time += 1
        s.observe(ray)
        #expect(s.volume.state(key) == .unknown)
        #expect(s.volume.state(Key(hint.camera.position - Point(0, 0, 1.88))) == .unknown)
      }
    }
  }
}

@Test func solidEvidenceDoesNotLetGrazingRaysBypassAWarning() {
  for confirm in [true, false] {
    var s = room()
    let k = Key(Point(0.14, 1.08, -0.88))
    s.observe(sample(1, x: 0.14, z: 0, possible: 0.96))
    if confirm {
      var again = sample(2, x: 0.14, z: 0, possible: 1.18)
      again.camera.position.z += 0.22
      s.observe(again)
    } else {
      var neighbour = sample(2, x: 0.03, z: 1.16)
      neighbour.positionBound = 0.10
      neighbour.relativeError = 0.03
      s.observe(neighbour)
    }
    #expect(s.volume.state(k) == .solid)
    for i in 3...5 { s.observe(sample(Double(i), x: 0.03, z: 3)) }
    #expect(s.volume.state(k) == .solid)
  }
}

@Test func aWarningAlsoWithholdsNewCoarseAir() {
  let world = SimulatedWorld()
  var clear = room()
  clear.volume.atlas = SurveyGrid(world.space)
  var held = clear
  let p = Point(0.02, 1.08, 0)
  for i in 0..<3 {
    let w = 64, h = 36
    var view = DepthView(
      time: Double(i + 1), width: w, height: h, metres: .init(repeating: 0, count: w * h),
      lens: SimulatedWorld.lens,
      camera: SimulatedWorld.pose(at: Point(i == 0 ? 0 : i == 1 ? -0.28 : 0.28, 1.1, i == 0 ? 1.5 : 2.08), yaw: 0),
      relativeError: 0.01)
    view.positionBound = 0.01
    view.clearRanges = .init(
      metres: .init(repeating: 6, count: w * h), confidence: .init(repeating: 0.95, count: w * h))
    view.possibleObstacles = .init(repeating: 0, count: w * h)
    clear.observe(view)
    if i == 0 { view.possibleObstacles?[18 * w + 32] = 1.5 }
    held.observe(view)
  }
  #expect(clear.volume.open(Key(p), lifting: false))
  #expect(!held.volume.open(Key(p), lifting: false))
  #expect(clear.volume.atlas?.covers(p, p) == true)
  var late = sample(10, x: 0.02, z: 0, possible: 1.5)
  late.camera.position.z = 1.5
  clear.observe(late)
  #expect(clear.volume.atlas?.covers(p, p) == false)
  #expect(!clear.volume.open(Key(p), lifting: false))
}

@Test func wholeFlightCellNeedsEvidenceAtEveryPossibleProjection() {
  let k = Key(Point(0.08, 1.04, -0.88))
  for hints in [false, true] {
    var s = room()
    var v = sample(1, x: 0.08, z: 3)
    v.camera.position.y = 1.04
    v.positionBound = 0.12
    if !hints { v.possibleObstacles = nil }
    s.observe(v)
    #expect(s.volume.state(k) == .unknown)
    #expect(!s.volume.open(k, lifting: false))
  }
}

@Test func projectionIncludesCornersHeadingAndPosition() {
  var v = sample(1, x: 0.08, z: 3)
  v.camera.position.y = 1.04
  v.width = 64
  v.height = 36
  v.possibleObstacles = nil
  v.metres = .init(repeating: 4, count: 64 * 36)
  let k = Key(Point(0.08, 1.04, -2.8))
  func crosses(_ d: DepthView) -> Bool {
    let projection = Footprint(d, side: Key.size, bound: d.positionBound!)
    return projection.covered(k.centre - d.camera.position) { i, minimum in
      Double(d.metres[i]) > minimum
    }
  }
  #expect(crosses(v))
  var hole = v
  hole.metres[18 * 64 + 36] = 0
  #expect(!crosses(hole))
  var near = v
  near.metres = .init(repeating: 2.94, count: 64 * 36)
  #expect(!crosses(near))
  // The extra position allowance alone brings a missing sample into view.
  let index = 18 * 64 + 41
  v.metres[index] = 0
  #expect(crosses(v))
  v.positionBound = 0.175
  #expect(!crosses(v))
}

@Test func backgroundBesideALegCannotAuthorizeASweep() {
  // Simulate a return grid that resolves only the wall behind a 35 mm
  // leg. Repeat the reviewer's three guard boxes and 91 swept origins.
  var s = room()
  for i in 0..<12 {
    let camera = SimulatedWorld.pose(at: Point(0.5 * sin(Double(i)), 1.2, 1.3), yaw: 0)
    var v = DepthView(time: Double(i), width: 64, height: 36,
      metres: (0..<(64 * 36)).map { ($0 + $0 / 64 + i).isMultiple(of: 2) ? 3.3 : 0 },
      lens: SimulatedWorld.lens, camera: camera, relativeError: 0.06)
    v.positionBound = 0.08
    s.observe(v)
  }
  for extra in [0.08, 0.16, 0.24] {
    let h = Point(0.198, 0.06, 0.198) + extra
    for x in -3...3 {
      for y in 0...12 {
        let p = Point(Double(x) * 0.04, 0.9 + Double(y) * 0.05, 0.13)
        #expect(s.volume.freeTravel(from: p, along: [0, 0, -1], halfExtents: h, limit: 0.6) < 0.6)
      }
    }
  }
}

@Test func distinctCrossingsForUnknownAndMeasuredAir() {
  let k = Key(Point(0.08, 1.04, -0.88))
  for measured in [false, true] {
    var s = room()
    if measured { s.observe(sample(1, x: 0.08, z: 0.96)) }
    let closed: Volume.State = measured ? .solid : .unknown
    func pass(_ x: Double, _ bound: Double = 0) {
      var d = sample(s.last.isFinite ? s.last + 1 : 1, x: x, z: 3)
      d.width = 33
      d.height = 19
      d.metres = .init(repeating: 3, count: 33 * 19)
      d.possibleObstacles = nil
      d.positionBound = bound
      s.observe(d)
    }
    for _ in 0..<4 { pass(0.08) }
    #expect(s.volume.state(k) == closed)
    pass(0.28, 0.04)
    #expect(s.volume.state(k) == closed)
    pass(-0.16)
    #expect(s.volume.state(k) == (measured ? .solid : .free))
    if measured {
      #expect(s.volume.landingShaft(at: [0.08, 1.45, -0.88], halfExtents: Point(repeating: 0.1)) == .blocked)
    }
    pass(0.32)
    #expect(s.volume.state(k) == .free)
    s.observe(sample(s.last + 1, x: 0.08, z: 0.96))
    pass(0.32)
    #expect(s.volume.state(k) == .solid)
  }
}

@Test func isolatedLampReturnIsAWarningOnly() {
  var s = room()
  s.observe(sample(1, x: 0.08, z: 0, possible: 5.12))
  let k = Key(Point(0.08, 1.08, -5.04))
  #expect(s.possible[k] != nil)
  #expect(s.withheld.contains(k))
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -2.96))) == .unknown)
}

@Test func warningStopsBothRoutesAndGuardEvenOverEstablishedAir() {
  var s = room()
  for x: Int32 in -5...5 {
    for y: Int32 in 3...11 {
      for z: Int32 in -10...5 { s.volume.mark(Key(x, y, z), solid: false) }
    }
  }
  let p = Point(0, 1.12, 0.1)
  let aim = Point(0, 0, -1)
  let h = Point(0.33, 0.19, 0.33)
  let q = p + aim * 0.8
  let before = s.volume
  #expect(before.freeTravel(from: p, along: aim, halfExtents: h, limit: 0.8) == 0.8)
  var index = StationIndex(before)
  let originallyAllowed = index.fits(q, h)
  #expect(originallyAllowed)
  for i in 0..<20 {
    var d = sample(Double(i), x: 0.08, z: 0, possible: 1.5 + Float(i) * 0.001)
    d.camera.position.z = 0.9
    s.observe(d)
  }
  #expect(s.volume.freeTravel(from: p, along: aim, halfExtents: h, limit: 0.8) < 0.8)
  #expect(!s.volume.clear(p, q, h))
  index = StationIndex(s.volume)
  let stillAllowed = index.fits(q, h)
  #expect(!stillAllowed)
  #expect(before.clear(p, q, h))
  #expect(s.volume.observation == -.infinity)
}
