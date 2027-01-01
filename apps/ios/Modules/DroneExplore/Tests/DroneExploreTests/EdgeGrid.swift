import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private struct GridSample {
  var view: DepthView
  var possibleObstacles: [Float]?
  var camera: Pose {
    get { view.camera }
    set { view.camera = newValue }
  }
}

extension Survey {
  fileprivate mutating func observe(_ sample: GridSample, spin: Bool = false) {
    observe(sample.view, spin: spin, possibleObstacles: sample.possibleObstacles)
  }
}

private func sample(_ time: Double, x: Double, z: Float, possible: Float = 0) -> GridSample {
  let pose = SimulatedWorld.pose(at: Point(x, 1.08, 0.08), yaw: 0)
  var d = DepthView(time: time, width: 1, height: 1, metres: [z], lens: SimulatedWorld.lens,
    camera: pose, relativeError: 0)
  d.positionBound = 0
  return GridSample(view: d, possibleObstacles: [possible])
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

@Test func unconfirmedReturnDoesNotClearOrClose() {
  var s = room()
  let k = Key(Point(0.08, 1.08, -0.88))
  s.observe(sample(1, x: 0.08, z: 0, possible: 0.96))
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -0.40))) == .unknown)
  s.observe(sample(2, x: 0.08, z: 3))
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -1.52))) == .unknown)
  var old = room()
  old.observe(sample(1, x: 0.08, z: 3))
  #expect(old.volume.state(k) == .free)
  old.observe(sample(2, x: 0.08, z: 0, possible: 0.96))
  old.observe(sample(3, x: 0.08, z: 0, possible: 0.96))
  #expect(old.volume.state(k) == .free)
  var other = sample(4, x: 0.08, z: 0, possible: 1.20)
  other.camera.position.z += 0.24
  old.observe(other)
  #expect(old.volume.state(k) == .solid)
}

@Test func denseSpinRequiresCentralEvidence() {
  var s = room()
  let key = Key(Point(0.08, 1.04, -0.88))
  var ray = sample(1, x: 0.02, z: 3)
  ray.possibleObstacles = nil
  ray.camera.position.y = 1.04
  s.observe(ray, spin: true)
  #expect(s.volume.state(key) == .unknown)
  ray.camera.position.x = 0.08
  s.observe(ray, spin: true)
  #expect(s.volume.state(key) == .free)
}

@Test func possibleForegroundTruncatesTheMorePreciseRayBeforeItCanUndoABand() {
  var s = room()
  let k = Key(Point(0.08, 1.08, -0.88))
  s.observe(sample(1, x: 0.08, z: 3))
  #expect(s.volume.state(k) == .free)
  var rough = sample(2, x: 0.08, z: 1.2)
  rough.view.relativeError = 0.14
  s.observe(rough)
  #expect(s.volume.state(k) == .solid)
  s.observe(sample(3, x: 0.08, z: 3, possible: 0.96))
  #expect(s.volume.state(k) == .solid)
  var confirmed = sample(4, x: 0.08, z: 3, possible: 1.2)
  confirmed.camera.position.z += 0.24
  confirmed.view.relativeError = 0
  s.observe(confirmed)
  #expect(s.volume.state(k) == .solid)
  s.observe(sample(5, x: 0.08, z: 3))
  #expect(s.volume.state(k) == .solid)
}

@Test func warningNeedsAnIndependentThroughRay() {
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
  ray.view.time += 1
  ray.view.positionBound = 0.09
  s.observe(ray)
  #expect(s.possible[k] != nil)
  ray.view.positionBound = 0
  ray.view.time += 1
  ray.view.relativeError = 0.14
  s.observe(ray)
  #expect(s.possible[k] != nil)
  ray.view.time += 1
  ray.view.relativeError = 0.08
  s.observe(ray)
  #expect(s.possible[k] == nil)
  #expect(s.volume.state(k) == .unknown)
  #expect(s.volume.state(Key(Point(0.08, 1.08, -1.52))) == .unknown)
  ray.view.time += 1
  s.observe(ray)
  #expect(s.volume.state(k) == .free)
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
