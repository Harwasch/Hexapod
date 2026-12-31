import DroneKit
import DroneSimulated
import Testing

@Test func depthAndSweep() {
  let w = SimulatedWorld()
  let p = SimulatedWorld.pose(at: .init(0, 1, 0), yaw: 0)
  let frame = w.render(camera: p, width: 101, height: 55)
  #expect(frame.depth.metres[27 * 101 + 50] == Float(-w.space.outline[0].y))
  #expect(frame.picture.rgb?.count == 101 * 55 * 3)
  #expect(w.render(camera: p, width: Int.max).picture.luma.isEmpty)
  let leg = w.boxes.first { $0.finish == .brass }!
  let m = (leg.low + leg.high) / 2
  #expect(leg.intersects(from: m - .init(1, 0, 0), to: m + .init(1, 0, 0)))
  #expect(!leg.intersects(from: m - .init(1, 0, -0.04), to: m + .init(1, 0, 0.04)))
}

@Test func repeatableHomesAndNoisySpin() {
  for i in 0..<8 {
    let w = SimulatedWorld(home: i, seed: .max)
    let p = SimulatedWorld.pose(at: .init(0, 1, 0), yaw: 0.4, pitch: -0.31)
    let view = w.render(camera: p)
    #expect(view.picture == SimulatedWorld(home: i, seed: .max).render(camera: p).picture)
    #expect(view.depth.metres.contains { $0 > 0 })
  }
  let w = SimulatedWorld()
  let spin = w.spinScan(range: 3)
  #expect(spin.keyframes.count == 26)
  #expect(spin.triangles.count > 3000)
  #expect(spin.triangles.allSatisfy { $0 < spin.vertices.count })
  let frame = spin.keyframes[0]
  #expect(frame.depth.metres.contains(0))
  #expect(frame.depth.metres.max()! <= 3 * 1.012)
  #expect(frame.depth.metres != w.depth(camera: frame.depth.camera).metres)
}

@Test func doorsAndPersonAreSolidGeometry() {
  var w = SimulatedWorld(home: 6)
  let p = w.doorway!
  let box = SimulatedWorld.profile.halfExtents
  #expect(w.clearance(at: p, halfExtents: box) > 0)
  w.closeDoor()
  #expect(w.clearance(at: p, halfExtents: box) == 0)
  let centre = SIMD3<Double>(0, 1, 0)
  w.movePerson(to: .zero)
  #expect(w.clearance(at: centre, halfExtents: box) == 0)
  w.movePerson(to: nil)
  #expect(w.clearance(at: centre, halfExtents: box) > 0)
}

@Test func industrialAndSlopingSites() throws {
  let factory = SimulatedWorld(site: .factory)
  #expect(factory.space.outline[2] - factory.space.outline[0] == .init(110, 66))
  let w = SimulatedWorld(site: .property)
  let size = w.space.outline[2] - w.space.outline[0]
  #expect(abs(size.x * size.y - 8093.7128448) < 0.001)
  let eye = SimulatedWorld.pose(at: .init(8, 2, 0), yaw: 0, pitch: -.pi / 2)
  let depth = w.depth(camera: eye, width: 1, height: 1)
  #expect(abs(Double(depth.metres[0]) - (2 - w.groundHeight(x: 8))) < 1e-5)
  let wire = try #require(w.boxes.first { $0.finish == .wire })
  let mid = (wire.low + wire.high) / 2
  #expect(w.clearance(at: mid, halfExtents: .zero) == 0)
  let blind = w.depth(
    camera: SimulatedWorld.pose(at: mid + SIMD3(0, 0, 1), yaw: 0), width: 1, height: 1)
  #expect(blind.metres[0] == 0 || blind.metres[0] > 5)
  #expect(throws: DroneFailure.self) { try w.launching(at: .init(.nan, 0)) }
  #expect(try w.launching(at: .init(-10, 0)).launch.position.y < 0)
}

@Test func simulatedSafetyEvidenceAndEnvironmentalFaults() async throws {
  let w = SimulatedWorld(site: .courtyard)
  let drone = SimulatedDrone(world: w)
  _ = await drone.connect()
  let start = await drone.advance(by: 0.5)
  try await drone.takeOff()
  let up = await drone.advance(by: 4)
  #expect((up.telemetry.sourceOrder ?? 0) > (start.telemetry.sourceOrder ?? 0))
  await drone.inject(.gpsJump)
  await drone.inject(.gust)
  let shifted = await drone.advance(by: 0.5)
  #expect(shifted.gps.position.x > 10)
  #expect(shifted.truth.velocity.x > 0.1)
  #expect((shifted.estimate().body?.position.x ?? 100) < 1)
  try await drone.land()
  await drone.inject(.vehicle)
  #expect(await drone.advance(by: 2).truth.body.position.y > 0.9)
  let down = await drone.advance(by: 6)
  #expect(!down.contact && down.flight == .grounded)
}

@Test func distantTextureDoesNotBecomeSkyDepth() {
  let w = SimulatedWorld(home: 7)
  let p = SIMD3<Double>(0, 1.2, 0)
  let horizon = w.depth(
    camera: SimulatedWorld.pose(at: p, yaw: 0, pitch: 0.45), width: 1, height: 1)
  let sky = w.depth(camera: SimulatedWorld.pose(at: p, yaw: 0, pitch: 1.5), width: 1, height: 1)
  #expect(horizon.metres[0] > 6)
  #expect(sky.metres == [0])
}

@Test func distanceStressCannotInventALock() async throws {
  let world = SimulatedWorld(site: .factory)
  let drone = SimulatedDrone(world: world)
  _ = await drone.connect()
  _ = await drone.advance(by: 0.3)
  try await drone.takeOff()
  _ = await drone.advance(by: 4)
  for _ in 0..<60 {
    await drone.setSticks(.init(right: 0.55, up: 0, forward: 0, turn: 0))
    _ = await drone.advance()
  }
  let state = await drone.state()
  #expect(state.truth.body.position.x > 3)
  #expect(state.estimate(survey: true).error > 0.02)
  #expect(state.estimate(survey: true, trackerStress: true).state == .lost)
  #expect(state.estimate(survey: true, trackerStress: true).body == nil)
}

@Test func launchHeightUsesInstalledHull() {
  let h = SimulatedWorld.profile.halfExtents
  #expect(h.y == 0.032)
  #expect(SimulatedWorld(home: 1).launch.position.y == h.y)
}

@Test func draftEdgesCanDifferAcrossOpeningAndReverse() {
  let field = SimulatedDraught(k: 3, near: 2, far: -2, plane: -1, balanced: 2, reverseAt: 1, duration: 2)
  #expect(field.change(z: 0, elapsed: 0) == 0)
  #expect(field.change(z: -1.1, elapsed: 0.99) == -4)
  #expect(field.change(z: -1.1, elapsed: 1) == 0)
  #expect(SimulatedWorld.profile.rotorDrag == 1)
}

@Test func draughtPulseEndsWithoutLendingTheServoStrongerBrakes() async throws {
  let standard = SimulatedDraught()
  #expect(standard.change(z: 0, elapsed: 0) == 0.45)
  #expect(standard.change(z: 0, elapsed: 600) == 0.45)
  #expect(SimulatedDraught(duration: 0.65).change(z: 0, elapsed: 0.66) == 0)
  let drone = SimulatedDrone(world: .init(home: 7))
  _ = await drone.connect()
  try await drone.takeOff()
  _ = await drone.advance(by: 4)
  await drone.loseStationHold() // isolate the weak servo without gust cancellation
  await drone.setDraught(.init(k: 1, near: 2, far: 2, duration: 0.501))
  let edge = await drone.advance(by: 0.5).truth.velocity.x
  let after = await drone.advance(by: 0.01).truth.velocity.x
  #expect(edge > 0.4 && after < edge)
  // Still-air damping can assist the 0.9 m/s² servo after the pulse.
  #expect(edge - after <= (edge + 0.9) * 0.01)
}
