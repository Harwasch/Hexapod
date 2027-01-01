import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

struct RoomTourTests {}
extension RoomTourTests {
  static func damage(
    _ mode: String, frames: [SpinScan.Keyframe], world: SimulatedWorld, edge: Double
  ) -> [DepthView] {
    // Truth is used only to erase simulator pixels before making a sketch.
    let furniture = world.boxes.dropFirst().filter { b in
      b.low.z >= edge && b.high.y < world.space.ceiling - 0.1 && b.high.y > 0.25
    }.max { a, b in (a.high - a.low).norm < (b.high - b.low).norm }
    var result = [DepthView]()
    for frame in frames {
      var d = frame.depth
      let f = d.camera.rotate([0, 0, -1])
      if mode == "quarter", f.x >= 0, f.z < 0 { continue }
      if mode == "offset" {
        let q = d.camera.rotation
        let half = Double.pi / 360
        let rotated = q * cos(half) + SIMD4(q.z, q.w, -q.x, -q.y) * sin(half)
        d.camera = Pose(position: d.camera.position + P(0.05, 0, 0), rotation: rotated)
      }
      if mode == "wall" || mode == "furniture" {
        for i in d.metres.indices where d.metres[i] > 0 {
          let u = ((Double(i % d.width) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
          let v = (d.lens.cy - (Double(i / d.width) + 0.5) / Double(d.height)) / d.lens.fy
          let p = d.camera.position + d.camera.rotate([u, v, -1]) * Double(d.metres[i])
          if (mode == "wall" && abs(p.x - world.space.outline[2].x) < 0.16)
            || (mode == "furniture" && (furniture?.distance(from: p) ?? .infinity) < 0.16)
          {
            d.metres[i] = 0
          }
        }
      }
      result.append(d)
    }
    return result
  }

  static func localMap(_ scan: SpinScan, space: ScanSpace, mission: Mission) throws -> Survey {
    // Synchronous replay of the phone branch's begin() sensor path.
    // Keep large value snapshots out of the Linux async test frame.
    let profile = SimulatedWorld.profile
    var fresh = Survey(volume: Volume(space: space, launch: scan.launch.position))
    fresh.volume.launchRise = profile.fullStick?.takeOffExcursion ?? 0
    fresh.volume.limit = space.ceiling
    fresh.volume.speedCap = profile.speedCap
    for mark in scan.exclusions { try fresh.volume.exclude(mark) }
    if let placement = scan.placementDepth {
      fresh.volume.measurePlacement(
        placement, floor: scan.launch.position.y - profile.halfExtents.y)
    }
    for f in scan.keyframes {
      fresh.observe(f.depth, spin: true)
      fresh.landmarks.observe(f.depth, picture: f.picture)
    }
    try fresh.volume.mesh(scan)
    let volume = fresh.volume
    let h = P(hypot(0.14, 0.14), 0.06, hypot(0.14, 0.14)) + 0.08
    let p = scan.launch.position
    let shaft = volume.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 1.32)
    // Limit the probe to the measured launch prism. No other free air
    // from the phone can erase hints in the proposed room.
    var copy = Volume(space: space, launch: p)
    let low = Key(p - h)
    let high = Key(p + P(0, 1.32, 0) + h)
    for x in low.x...high.x {
      for y in low.y...high.y {
        for z in low.z...high.z {
          let k = Key(x, y, z)
          if volume.state(k) == .free { copy.mark(k, solid: false) }
        }
      }
    }
    print("SHAFT", shaft)
    copy.mission = mission
    copy.ground = false
    return Survey(volume: copy)
  }
}
