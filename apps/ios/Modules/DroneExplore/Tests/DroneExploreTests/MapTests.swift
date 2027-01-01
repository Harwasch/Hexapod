import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

// Two fresh broadside pictures of a clear shaft, floor and back wall.
// The phone cannot supply the surrounding air required by a landing box.
func observeShaftFromAir(_ survey: inout Survey) {
  for (i, y) in [0.55, 1.25].enumerated() {
    let lens = SimulatedWorld.lens
    let camera = SimulatedWorld.pose(at: [0, y, 1.65], yaw: 0)
    var d = measured(
      time: 0.1 + Double(i) * 0.2, width: 96, height: 54,
      metres: Array(repeating: 3.5, count: 96 * 54), lens: lens, camera: camera, relativeError: 0.01
    )
    for k in d.metres.indices {
      let slope = ((Double(k / 96) + 0.5) / 54 - lens.cy) / lens.fy
      if slope > 0 { d.metres[k] = min(3.5, Float(y / slope)) }
    }
    survey.observe(d)
  }
}

@Test func padAndWalls() throws {
  let world = SimulatedWorld()
  let scan = world.spinScan()
  var survey = Survey(volume: Volume(space: world.space, launch: scan.launch.position))
  for f in scan.keyframes { survey.observe(f.depth, spin: true) }
  try survey.volume.mesh(scan)
  let p = scan.launch.position
  let h = Point(0.32, 0.18, 0.32)
  // A sweep reaching the third column is outside the launch prism.
  #expect(survey.volume.freeTravel(from: p, along: .init(0, 1, 0), halfExtents: h, limit: 1.2) == 0)
  observeShaftFromAir(&survey)
  let map = survey.volume
  let shaft = Point(0.27, 0.14, 0.27)
  #expect(map.freeTravel(from: p, along: .init(0, 1, 0), halfExtents: shaft, limit: 1.2) == 1.2)
  #expect(map.freeTravel(from: p, along: .init(0, 1, 0), halfExtents: h, limit: 1.2) == 0)
  #expect(map.freeTravel(from: p, along: .init(0, -1, 0), halfExtents: h, limit: 1.2) == 0)
  let centre = Point(0, 1.2, 0)
  #expect(map.fits(centre, h))
  #expect(!map.clear(centre, Point(0, 1.2, -3), h))
  #expect(map.freeTravel(from: centre, along: .init(1, 0, 0), halfExtents: h, limit: .nan) == 0)
}

@Test func uncertaintyMotionAndReordering() {
  let w = SimulatedWorld()
  var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  let camera = SimulatedWorld.pose(at: Point(0, 1, 0), yaw: 0)
  func see(_ time: Double, _ z: Float) {
    s.observe(
      measured(
        time: time, width: 1, height: 1, metres: [z], lens: SimulatedWorld.lens,
        camera: camera, relativeError: 0.1))
  }
  let near = Key(Point(0, 1, -0.9))
  see(0, .nan)
  #expect(s.volume.state(near) == .unknown)
  see(1, 2)
  #expect(s.volume.state(near) == .free)
  see(2, 1)
  #expect(s.volume.state(near) == .solid)
  for t in [0, 1, 2, 3, 4] { see(Double(t), 2) }
  #expect(s.volume.state(near) == .solid)
  see(5, 2)
  #expect(s.volume.state(near) == .free)
}

@Test func hostileDepthAndMeshFailClosed() throws {
  let w = SimulatedWorld()
  var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  var d = w.depth(camera: SimulatedWorld.pose(at: .init(0, 1, 0), yaw: 0))
  d.relativeError = .nan
  s.observe(d)
  d.relativeError = 0
  d.width = Int.max
  s.observe(d)
  d.width = 96
  d.camera.position.x = .infinity
  s.observe(d)
  #expect(s.volume.evidence.isEmpty)
  #expect(throws: DroneFailure.self) {
    try s.volume.mesh(
      SpinScan(
        vertices: [.zero], triangles: [0, 0, UInt32.max],
        keyframes: [], launch: w.launch))
  }
  var space = w.space
  space.outline.swapAt(0, 1)
  #expect(!space.valid)
}

@Test func parallaxRequiresDifferentPositions() {
  var s = Sight(direction: .init(0, 0, -1))
  s.see(.init(0, 0, -1))
  #expect(!s.covered)
  s.see(.init(1, 0, 0))
  #expect(s.covered)
}

@Test func ceilingUncertaintyDoesNotManufactureADoorway() {
  let w = SimulatedWorld()
  var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  // A genuine overhead beam remains closed even when the noisy ceiling does not.
  let camera = SimulatedWorld.pose(at: Point(0, 1, 0), yaw: 0, pitch: .pi / 2)
  s.observe(
    measured(
      time: 1, width: 1, height: 1, metres: [Float(w.space.ceiling - 1.09)],
      lens: SimulatedWorld.lens, camera: camera, relativeError: 0.06))
  #expect(s.volume.lintels.isEmpty)
  s.observe(
    measured(
      time: 2, width: 1, height: 1, metres: [1.1],
      lens: SimulatedWorld.lens, camera: camera, relativeError: 0.02))
  #expect(!s.volume.lintels.isEmpty)
}

@Test func landingNeedsShaftAndFloor() {
  let w = SimulatedWorld(home: 6)
  var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  let h = Point(0.37, 0.23, 0.37)
  let home = Point(0, 1.26, 0)
  #expect(!s.volume.canLand(home, h))
  for f in w.spinScan().keyframes { s.observe(f.depth, spin: true) }
  #expect(!s.volume.canLand(home, h))
  observeShaftFromAir(&s)
  #expect(s.volume.canLand(home, h))
  s.volume.mark(Key(Point(0, 0.5, 0)), solid: true)
  #expect(!s.volume.canLand(home, h))
}

@Test func anEmergencyDescentCannotCrossFurniture() {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: w.launch.position)
  let a = Point(-1, 1.5, 0)
  let b = Point(1, 1.5, 0)
  let h = Point(0.30, 0.18, 0.30)
  for x: Int32 in -10...10 {
    for z: Int32 in -4...4 {
      for y: Int32 in 0...12 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(map.clear(a, b, h))
  map.mark(Key(Point(0, 0.46, 0)), solid: true)
  #expect(!map.clear(a, b, h))
  let above = Point(0, 1.5, 0)
  #expect(!map.clear(a, above, h))
  #expect(map.clear(above, b, h))
}

private func measured(
  time: Double, width: Int, height: Int, metres: [Float], lens: Lens, camera: Pose,
  relativeError: Double
) -> DepthView {
  var d = DepthView(
    time: time, width: width, height: height, metres: metres, lens: lens, camera: camera,
    relativeError: relativeError)
  d.positionBound = 0
  return d
}
