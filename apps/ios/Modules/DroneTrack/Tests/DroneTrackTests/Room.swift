import DroneKit
import Foundation

enum Room {
  static let lens = Lens(fx: 0.65, fy: 312 / 270, cx: 0.5, cy: 0.5, calibrated: true)
  static let profile = DroneProfile(
    model: "Simulated", simulated: true,
    halfExtents: .init(repeating: 0.1), lens: lens, gimbalRange: -1.4...0.4,
    fullStick: nil, flightSeconds: 300)
  static func pose(_ x: Double = 0, _ z: Double = 0, yaw: Double = 0, y: Double = 1.3) -> Pose {
    Pose(position: [x, y, z], rotation: [0, sin(yaw / 2), 0, cos(yaw / 2)])
  }
  static func scan(_ keys: [SpinScan.Keyframe]) -> SpinScan {
    SpinScan(vertices: [], triangles: [], keyframes: keys, launch: pose(y: 0))
  }

  // Ray cast through the open front of a box with a freestanding panel inside.
  // Two scales of pigment, fixed to the surfaces in world metres.
  static func view(_ camera: Pose, _ time: Double, width w: Int = 480) -> SpinScan.Keyframe {
    let h = w * 9 / 16
    var pixels = [UInt8](repeating: 0, count: w * h)
    var depths = [Float](repeating: 0, count: w * h)
    let origin = camera.position
    let c = 1 - 2 * camera.rotation.y * camera.rotation.y
    let s = 2 * camera.rotation.y * camera.rotation.w
    for y in 0..<h {
      for x in 0..<w {
        let u = ((Double(x) + 0.5) / Double(w) - 0.5) / lens.fx
        let v = (0.5 - (Double(y) + 0.5) / Double(h)) / lens.fy
        let ray = SIMD3(c * u - s, v, -s * u - c)
        let side = ((ray.x < 0 ? -2.5 : 2.5) - origin.x) / ray.x
        let floor = ((v < 0 ? 0 : 2.8) - origin.y) / v
        let wall = ((ray.z < 0 ? -4.0 : 3.0) - origin.z) / ray.z
        var t = min(side, floor, wall)
        let panel = (-2.2 - origin.z) / ray.z
        let hit = origin + ray * panel
        if panel > 0 && hit.x > 0.35 && hit.x < 1.25 && hit.y < 1.8 { t = min(t, panel) }
        let p = origin + ray * t
        let a = t == side ? p.z : p.x
        let b = t == floor ? p.z : p.y
        func grain(_ scale: Double) -> UInt8 {
          var n = UInt32(truncatingIfNeeded: Int((a * scale).rounded(.down))) &* 2_654_435_769
          n ^= UInt32(truncatingIfNeeded: Int((b * scale).rounded(.down))) &* 2_246_822_519
          n = (n ^ (n >> 16)) &* 3_266_489_917
          return UInt8(n >> 26)
        }
        pixels[y * w + x] = 30 + 2 * grain(7) + grain(23)
        depths[y * w + x] = Float(t)
      }
    }
    return .init(
      picture: CameraFrame(time: time, width: w, height: h, luma: pixels, lens: lens),
      depth: DepthView(
        time: time, width: w, height: h, metres: depths, lens: lens,
        camera: camera, relativeError: 0.01))
  }
}
