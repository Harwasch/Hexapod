import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

private func sight(_ time: Double, _ distance: Float, _ error: Double, z: Double = 0) -> DepthView {
  var depth = DepthView(
    time: time, width: 1, height: 1, metres: [distance], lens: SimulatedWorld.lens,
    camera: SimulatedWorld.pose(at: [0.08, 1.2, z], yaw: 0), relativeError: error)
  depth.positionBound = 0.01
  return depth
}

@Test func betterRayReopensOnlyTheFringeOfAReturn() {
  let world = SimulatedWorld()
  var s = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let band = Key(Point(0.08, 1.2, -1.36)), hit = Key(Point(0.08, 1.2, -1.68))
  s.observe(sight(0, 3, 0.01), spin: true)
  #expect(s.volume.state(band) == .free)
  s.observe(sight(1, 1.68, 0.11))
  let before = s.volume
  #expect(before.state(band) == .solid && before.state(hit) == .solid)
  s.observe(sight(2, 0, 0.01))
  s.observe(sight(3, .nan, 0.01))
  s.observe(sight(1, 3, 0.01))
  #expect(s.volume.state(band) == .solid)
  s.observe(sight(4, 3, 0.01))
  #expect(s.volume.state(band) == .free)
  #expect(before.state(band) == .solid)
  for t in 5...10 { s.observe(sight(Double(t), 3, 0.01)) }
  #expect(s.volume.state(hit) == .solid)
  s.observe(sight(11, 3, 0.01, z: 0.4))
  #expect(s.volume.state(hit) == .solid)
  s.observe(sight(12, 3, 0.01, z: 0.8))
  #expect(s.volume.state(hit) == .free)
}

@Test func aLaterBandCannotDowngradeAHitOrLostTile() {
  let world = SimulatedWorld()
  var s = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let hit = Key(Point(0.08, 1.2, -1.36))
  s.observe(sight(0, 3, 0.01), spin: true)
  s.observe(sight(1, 1.36, 0.05))
  s.observe(sight(2, 1.68, 0.11))
  s.observe(sight(3, 3, 0.01))
  #expect(s.volume.state(hit) == .solid)
  s.volume.evidence.close(hit.tile)
  for t in 4...9 { s.observe(sight(Double(t), 3, 0.001, z: Double(t - 4) * 0.2)) }
  #expect(s.volume.state(hit) == .solid)
}
