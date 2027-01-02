import DroneKit
import Foundation
import Testing

@testable import DroneSimulated

/// The made-up home as a scan of itself, so that both can be compared.
private func scan(_ world: SimulatedWorld, step: Double = 0.025) throws -> ScannedRoom {
  let low = world.boxes.reduce(V(repeating: .infinity)) { pointwiseMin($0, $1.low) }
  let high = world.boxes.reduce(V(repeating: -.infinity)) { pointwiseMax($0, $1.high) }
  var room = try #require(ScannedRoom(from: low - 0.05, to: high + 0.05, step: step))
  for box in world.boxes {
    for axis in 0..<3 {
      let (i, j) = ((axis + 1) % 3, (axis + 2) % 3)
      for end in [box.low, box.high] {
        var a = end, b = end, c = end, d = end
        a[i] = box.low[i]; a[j] = box.low[j]
        b[i] = box.high[i]; b[j] = box.low[j]
        c[i] = box.high[i]; c[j] = box.high[j]
        d[i] = box.low[i]; d[j] = box.high[j]
        let tint = UInt32(box.tint.x) << 16 | UInt32(box.tint.y) << 8 | UInt32(box.tint.z)
        room.add(a, b, c) { _, _ in tint }
        room.add(a, c, d) { _, _ in tint }
      }
    }
  }
  room.finish()
  return room
}

@Test func aScannedRoomLooksAndBumpsLikeTheOneItWasTakenFrom() throws {
  var home = SimulatedWorld(home: 0)
  home.furnish()
  let copy = SimulatedWorld(scanned: try scan(home), space: home.space)
  for (at, yaw, pitch) in [(V(0, 1.2, 0), 0.3, 0.0), (V(0.4, 0.9, -0.5), 2.1, -0.4), (V(-0.6, 1.5, 0.4), 4.4, 0.2)] {
    let pose = SimulatedWorld.pose(at: at, yaw: yaw, pitch: pitch)
    let real = home.depth(camera: pose, width: 96, height: 54).metres
    let seen = copy.depth(camera: pose, width: 96, height: 54).metres
    let gaps = zip(real, seen).map { abs($0 - $1) }.sorted()
    // A block sticks out of its surface by at most its own size, more where the surface is steep.
    #expect(gaps[gaps.count / 2] < 0.035)
    #expect(gaps[gaps.count * 95 / 100] < 0.12)
    #expect(!seen.contains(0))
  }
  var rng = Noise(state: 5)
  let h = V(0.14, 0.05, 0.14)
  for _ in 0..<400 {
    let p = V(rng.sample() * 2.2, 1.2 + rng.sample() * 0.9, rng.sample() * 1.8)
    let real = home.clearance(at: p, halfExtents: h)
    let seen = copy.clearance(at: p, halfExtents: h)
    if real > 0.05, real < 0.25 { #expect(abs(real - seen) < 0.06, "\(p)") }
    // A scan is a skin: inside a cupboard there is nothing to touch.
    if real == 0, !home.boxes.contains(where: { $0.distance(from: p) == 0 }) { #expect(seen < 0.03) }
    if real > 0.1 { #expect(!copy.bumps(from: p, to: p, halfExtents: h)) }
  }
  #expect(copy.bumps(from: V(0, 1.2, 0), to: V(4, 1.2, 0), halfExtents: h))
}

@Test func aHoleInTheScanIsUnknownAndNotFree() throws {
  var room = try #require(ScannedRoom(from: V(-2, 0, -2), to: V(2, 2, 2)))
  room.add(V(-2, 0, -1), V(0, 0, -1), V(0, 2, -1)) { _, _ in 0xff0000 }
  room.finish()
  let world = SimulatedWorld(scanned: room, space: SimulatedWorld().space)
  let view = world.render(camera: SimulatedWorld.pose(at: V(-0.5, 0.8, 0.5), yaw: 0), width: 64, height: 36)
  #expect(view.depth.metres.contains(0))
  #expect(view.picture.rgb![3 * (18 * 64 + 31)] == 255)
}
