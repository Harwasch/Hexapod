import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSupport

// Oracle used ONLY by this counterfactual. Replace the simulator perturbation
// (including yaw) by translation of exactly b along its original drift direction.
// The same measurement also made a mesh vertex, in frame and raster order.
private func stressed(_ input: SpinScan, world: SimulatedWorld, b: Double) throws -> SpinScan {
  var scan = input
  var next = 0
  for i in scan.keyframes.indices {
    var d = input.keyframes[i].depth
    let error = world.phonePose(Pose(position: .zero, rotation: [0, 0, 0, 1]), time: d.time)
    let length = sqrt(dot(error.position, error.position))
    let delta = error.position * (b / length - 1)
    let q = d.camera.rotation
    d.camera.position += delta
    d.camera.rotation = q * error.rotation.w - SIMD4(q.z, q.w, -q.x, -q.y) * error.rotation.y
    d.positionBound = b
    scan.keyframes[i].depth = d
    if next == scan.vertices.count { continue }
    let old = input.keyframes[i].depth
    for j in old.metres.indices where old.metres[j] > 0 {
      guard next < scan.vertices.count, let source = old.sample(j), let changed = d.sample(j),
        (source - World(input.vertices[next])).length < 0.0001
      else { throw DroneFailure.refused("Spin mesh order") }
      scan.vertices[next] = SIMD3<Float>(changed)
      next += 1
    }
  }
  #expect(next == input.vertices.count)
  return scan
}

private struct Score {
  var clear = 0, shaft = 0, free = 0, inside = 0, overlap = 0, badShaft = 0, below = 0
}

private func score(_ scan: SpinScan, world: SimulatedWorld) async throws -> Score {
  let explorer = DroneExplorer()
  try await explorer.begin(
    scan: scan, space: world.space, profile: SimulatedWorld.profile, resume: nil)
  let snapshot = await explorer.freeSpace()
  let map = try #require(snapshot as? Volume)
  let p = scan.launch.position
  let r = hypot(0.14, 0.14)
  let h = World(r, 0.06, r) + 0.08
  let lo = Key(p - h)
  let hi = Key(p + World(0, 1.32, 0) + h)
  var result = Score()
  if map.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 1.32) == 1.32 {
    result.clear = 1
  }
  // Volume.mark indexes every column ever voted free. Survey caps rays at
  // 12 m. Test all free cells, even outside the fence. Treat the sloped
  // floor analytically and require positive volume for cube intersection.
  let heights = scan.keyframes.map { $0.depth.camera.position.y }
  let low = Key(World(0, heights.min()! - 12, 0)).y
  let high = Key(World(0, heights.max()! + 12, 0)).y
  func face(_ i: Int32) -> Double { Double(i) * Key.size }
  for column in map.allowed.keys {
    let c = column.centre
    let boxes = world.boxes.dropFirst().filter {
      $0.low.x < face(column.x + 1) && $0.high.x > face(column.x)
        && $0.low.z < face(column.z + 1) && $0.high.z > face(column.z)
    }
    let ground = world.groundHeight(x: c.x)
    let floorHigh = max(
      world.groundHeight(x: face(column.x)), world.groundHeight(x: face(column.x + 1)))
    for y in low...high {
      let k = Key(column.x, y, column.z)
      guard map.state(k) == .free else { continue }
      result.free += 1
      let v = k.centre
      let inShaft =
        (lo.x...hi.x).contains(k.x) && (lo.z...hi.z).contains(k.z)
        && (lo.y...hi.y).contains(y)
      if inShaft { result.shaft += 1 }
      if v.y < ground { result.below += 1 }
      if v.y < ground
        || boxes.contains(where: {
          (v - $0.low).min() > 0 && ($0.high - v).min() > 0
        })
      {
        result.inside += 1
      }
      if face(y) < floorHigh
        || boxes.contains(where: {
          face(y + 1) > $0.low.y && face(y) < $0.high.y
        })
      {
        result.overlap += 1
        if inShaft { result.badShaft += 1 }
      }
    }
  }
  return result
}

private func sweep(_ name: String) async throws {
  for seed in 1...18 {
    let site = try Site(name, seed: UInt64(seed), layout: seed % 8)
    let original = site.spin()
    // Also ask what an improved registration alone could buy the recorder,
    // without synthetic walking pairs, clear ranges or the smaller depth sigma.
    var recorder = try site.launchScan(mode: "measured")
    for cm in [0, 1, 2, 3, 4, 5, 6, 8, 10] {
      let b = Double(cm) / 100
      var native = original
      for i in native.keyframes.indices { native.keyframes[i].depth.positionBound = b }
      for i in recorder.keyframes.indices { recorder.keyframes[i].depth.positionBound = b }
      let shifted = try stressed(original, world: site.world, b: b)
      for (mode, scan) in [("native", native), ("stress", shifted), ("recorder", recorder)] {
        let s = try await score(scan, world: site.world)
        #expect(s.inside <= s.overlap && s.overlap <= s.free && s.badShaft <= s.shaft)
        print(
          "sensitivity", name, seed, mode, cm, s.clear, s.shaft, s.free, s.inside, s.overlap,
          s.badShaft, s.below)
      }
    }
  }
}

@Test func sensitivity() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_SENSITIVITY"] == "1" else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for name in ["home", "factory", "ranch"] {
      group.addTask { try await sweep(name) }
    }
    try await group.waitForAll()
  }
}
