import DroneKit
import DroneSimulated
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
