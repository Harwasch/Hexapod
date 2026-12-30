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
