import Capture
import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSupport

// Positions and the room outline are held fixed across all three trials.
// No tracker, flight loop or aircraft. This is a necessary map check only.
private func measure(_ scan: SpinScan, space: ScanSpace) async throws -> (Int, Bool) {
  let explorer = DroneExplorer()
  let profile = SimulatedWorld.profile
  try await explorer.begin(scan: scan, space: space, profile: profile, resume: nil)
  let snapshot = await explorer.freeSpace()
  let map = try #require(snapshot as? Volume)
  let p = scan.launch.position
  // Match the diagnostic prism in out/depth/factory/launch.py, including its margin.
  let r = hypot(0.14, 0.14)
  let h = World(r, 0.06, r) + 0.08
  let distance = map.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 1.32)
  let low = Key(p - h)
  let high = Key(p + World(0, 1.32, 0) + h)
  var free = 0
  for x in low.x...high.x {
    for y in low.y...high.y {
      for z in low.z...high.z where map.state(Key(x, y, z)) == .free { free += 1 }
    }
  }
  return (free, distance == 1.32)
}

// Give SpinCapture only recorder-sized luma, depth, confidence and reported
// transforms. Never carry over the simulator's bound or its synthetic clear ranges.
private func capture(_ frame: SpinScan.Keyframe) throws -> SpinScan.Keyframe? {
  let d = frame.depth
  let f = frame.picture
  let w = d.width
  let h = d.height
  guard d.metres.contains(where: { (0.15...10).contains($0) }) else { return nil }
  var luma = [UInt8](repeating: 0, count: w * h)
  for i in luma.indices {
    let x = (2 * (i % w) + 1) * f.width / (2 * w)
    let y = (2 * (i / w) + 1) * f.height / (2 * h)
    luma[i] = f.luma[y * f.width + x]
  }
  let p = d.camera.position
  let x = d.camera.rotateRay([1, 0, 0])
  let y = d.camera.rotateRay([0, 1, 0])
  let z = d.camera.rotateRay([0, 0, 1])
  let a = Double(w)
  let b = Double(h)
  let k = d.lens
  let input = CaptureFrame(
    index: 0, timestamp: 0,
    transform: [x.x, y.x, z.x, p.x, x.y, y.y, z.y, p.y, x.z, y.z, z.z, p.z, 0, 0, 0, 1],
    intrinsics: [k.fx * a, 0, k.cx * a, 0, k.fy * b, k.cy * b, 0, 0, 1],
    imageWidth: w, imageHeight: h, trackingState: "normal",
    depth: DepthReference(file: "d.f32", confidence: "c", width: w, height: h))
  var spin = SpinCapture(origin: d.time)
  try spin.append(
    input, luma: luma, depth: d.metres.withUnsafeBytes { Data($0) },
    mask: Data(d.metres.map { $0 > 0 ? 2 : 0 }), relativeError: 0.02)
  return spin.frames.first
}

private func checked(_ scan: SpinScan, world: SimulatedWorld) throws -> SpinScan {
  // One extra placement observation, vertically above the surveyed pad.
  let time = Double(scan.keyframes.count) * 0.5
  let camera = SimulatedWorld.pose(
    at: world.launch.position + World(0, 2.05 - SimulatedWorld.profile.halfExtents.y, 0),
    yaw: 0, pitch: -.pi / 2)
  var tap = world.render(camera: camera, time: time, rgb: false)
  tap.depth = world.phoneDepth(camera: camera, time: time)
  let observation = try capture(tap)
  let reference = try #require(observation)
  let registration = SpinRegistration(reference)
  var result = scan
  result.keyframes = try scan.padSpin.keyframes.compactMap { frame in
    guard var key = try capture(frame) else { return nil }
    #expect(key.depth.positionBound == nil)
    key.depth.positionBound = registration.bound(for: key)
    return key
  }
  return result
}

@Test func launchMapReplay() async throws {
  for name in ["home", "factory", "ranch"] {
    var passed = [0, 0, 0]
    var free = passed
    var stamped = passed
    var count = 0
    for seed in 1...18 {
      let site = try Site(name, seed: UInt64(seed), layout: seed % 8)
      let original = site.spin()
      count += original.keyframes.count
      var unstamped = original
      for i in unstamped.keyframes.indices { unstamped.keyframes[i].depth.positionBound = nil }
      let measured = try checked(original, world: site.world)
      for (i, scan) in [original, unstamped, measured].enumerated() {
        let (cells, ok) = try await measure(scan, space: site.world.space)
        let views = scan.keyframes.filter { $0.depth.positionBound != nil }.count
        print("map", name, seed, i, views, cells, ok)
        stamped[i] += views
        free[i] += cells
        if ok { passed[i] += 1 }
      }
    }
    print("total", name, "frames", count, "stamped", stamped, "free", free, "shafts", passed)
    #expect(stamped[0] == count)
    #expect(free[1] == 0 && passed[1] == 0)
  }
}

@Test func measuredRaysReachTheLaunchMap() async throws {
  let frame = try floorFrame(time: 1, shift: 24, reportedX: 0.51)
  let reference = try floorFrame(time: 2, shift: 0, reportedX: 0)
  let room = try SpinRoom(mesh: testBox(), centre: frame.depth.camera.position, frames: [frame])
  let before = try room.scan(launch: testPose)
  let after = try room.scan(launch: testPose, reference: reference)
  let bound = try #require(after.keyframes[0].depth.positionBound)
  let (old, _) = try await measure(before, space: room.space)
  let (new, _) = try await measure(after, space: room.space)
  print("control", "bound", bound, "free", old, new)
  #expect(old == 0 && new > old)
}
