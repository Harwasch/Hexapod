import DroneKit
import Foundation

/// A veto for the final downward view. An unchanged appearance does
/// not establish free volume, support strength, range or landing clearance.
/// Use alongside the shaft proof, never in its place.
public enum GroundAppearance: Sendable, Equatable {
  case unchanged(reference: [UInt8?])
  case changed
  case unknown

  private typealias V = SIMD3<Double>
  private typealias Pixel = SIMD2<Double>
  private struct Projection {
    let p: Pose
    let k: Lens
    func rotate(_ v: V, inverse: Bool = false) -> V {
      let q = p.rotation
      let u = V(q.x, q.y, q.z) * (inverse ? -1.0 : 1.0)
      func cross(_ a: V, _ b: V) -> V {
        V(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x)
      }
      return v + 2 * cross(u, v * q.w + cross(u, v))
    }
    var down: Bool {
      let q = p.rotation
      return (p.position * p.position).sum() < 1e8 && abs((q * q).sum() - 1) < 1e-5
        && rotate([0, 0, -1]).y < -0.965
    }
    func project(_ point: V) -> (Pixel, Double)? {
      let v = rotate(point - p.position, inverse: true)
      guard -v.z > 0.1 else { return nil }
      let uv = Pixel(k.cx - k.fx * v.x / v.z, k.cy + k.fy * v.y / v.z)
      guard (0...1).contains(uv.x), (0...1).contains(uv.y) else { return nil }
      return (uv, -v.z)
    }
    func ground(_ uv: Pixel, _ floor: Double) -> V? {
      let dir = rotate([(uv.x - k.cx) / k.fx, (k.cy - uv.y) / k.fy, -1])
      guard dir.y < -0.3 else { return nil }
      return p.position + dir * ((floor - p.position.y) / dir.y)
    }
  }

  /// Compare every current pixel in a conservative box around the
  /// footprint with an earlier independently ranged floor keyframe.
  /// radius is the physical horizontal sweep radius in metres. floorY
  /// comes from the mapped level surface in the spin frame.
  public static func compare(
    _ frame: CameraFrame, pose: PoseEstimate, now: Double,
    reference: SpinScan.Keyframe, floorY: Double,
    radius: Double
  ) -> Self {
    let old = reference.picture
    let depth = reference.depth
    let age = now - frame.time
    guard (0...0.15).contains(age), pose.time == frame.time, pose.preciseCameraLock(age: age),
      let camera = pose.camera, let body = pose.body, (0.05...1).contains(radius),
      old.time >= 0, old.time == depth.time, old.time < frame.time, old.luma != frame.luma,
      let bound = depth.positionBound, (0...0.05).contains(bound),
      (0...0.1).contains(depth.relativeError),
      (0.15...3).contains(camera.position.y - floorY),
      (0.15...3).contains(depth.camera.position.y - floorY),
      frame.lens.calibrated, old.lens.calibrated, depth.lens.calibrated,
      frame.lens.checked(frame.width, frame.height, count: frame.luma.count) != nil,
      old.lens.checked(old.width, old.height, count: old.luma.count) != nil,
      depth.lens.checked(depth.width, depth.height, count: depth.metres.count) != nil
    else { return .unknown }
    let live = Projection(p: camera, k: frame.lens)
    let ref = Projection(p: depth.camera, k: old.lens)
    let grid = Projection(p: depth.camera, k: depth.lens)
    guard live.down, ref.down else { return .unknown }

    // Project the bounding square. All four corners must be visible.
    // Never clip a footprint at an image edge or sample a sparse grid.
    let uncertainty = pose.positionBound(age: age) + bound
    let extent = radius + uncertainty
    let size = Pixel(Double(frame.width), Double(frame.height))
    var x0 = frame.width
    var y0 = frame.height
    var x1 = 0
    var y1 = 0
    for x in [-extent, extent] {
      for z in [-extent, extent] {
        for y in [-uncertainty - 0.05, uncertainty + 0.05] {
          let point = V(body.position.x + x, floorY + y, body.position.z + z)
          guard let (uv, _) = live.project(point) else { return .unknown }
          let pixel = uv * size - Pixel(repeating: 0.5)
          x0 = min(x0, Int(pixel.x.rounded(.down)))
          x1 = max(x1, Int(pixel.x.rounded(.up)))
          y0 = min(y0, Int(pixel.y.rounded(.down)))
          y1 = max(y1, Int(pixel.y.rounded(.up)))
        }
      }
    }
    guard x0 >= 1, y0 >= 1, x1 < frame.width - 1, y1 < frame.height - 1,
      x1 - x0 >= 32, y1 - y0 >= 32, (x1 - x0 + 1) * (y1 - y0 + 1) <= 262144
    else { return .unknown }
    let oldSize = Pixel(Double(old.width), Double(old.height))
    let depthSize = Pixel(Double(depth.width), Double(depth.height))
    var projected = [UInt8?](repeating: nil, count: frame.luma.count)
    // Overlapping 8x8 windows cover short final strips. A good average
    // elsewhere cannot hide a thin cable or an untextured patch.
    for j in stride(from: y0, through: y1, by: 8) {
      for i in stride(from: x0, through: x1, by: 8) {
        let x = min(i, x1 - 7)
        let y = min(j, y1 - 7)
        var dx = 0
        var dy = 0
        var light = 0
        for row in y..<(y + 8) {
          for col in x..<(x + 8) {
            let uv = Pixel(Double(col) + 0.5, Double(row) + 0.5) / size
            guard let point = live.ground(uv, floorY), let (t, _) = ref.project(point),
              let (g, z) = grid.project(point)
            else { return .unknown }
            let cell = g * depthSize
            let a = Int(cell.x)
            let b = Int(cell.y)
            guard a < depth.width, b < depth.height else { return .unknown }
            let range = Double(depth.metres[b * depth.width + a])
            guard range > 0, abs(range - z) + bound + 3 * range * depth.relativeError <= 0.05 else {
              return .unknown
            }
            let offset = t * oldSize - Pixel(repeating: 0.5)
            guard offset.x >= 0, offset.y >= 0 else { return .unknown }
            let u = Int(offset.x)
            let v = Int(offset.y)
            guard u + 1 < old.width, v + 1 < old.height else { return .unknown }
            let f = offset.x - Double(u)
            let h = offset.y - Double(v)
            func line(_ l: Int) -> Double {
              Double(old.luma[l]) * (1 - f) + Double(old.luma[l + 1]) * f
            }
            let k = v * old.width + u
            let expected = line(k) * (1 - h) + line(k + old.width) * h
            let index = row * frame.width + col
            let value = Int(frame.luma[index])
            // Match LandingView’s strict rule. Never adapt a projected
            // value using the current pixel, even for a one-code change.
            let sample = UInt8(clamping: Int(expected.rounded()))
            guard (24...231).contains(value) else { return .unknown }
            guard Int(sample) == value else { return .changed }
            projected[index] = sample
            let gx = abs(value - Int(frame.luma[index + (col == x1 ? -1 : 1)]))
            let gy = abs(value - Int(frame.luma[index + (row == y1 ? -frame.width : frame.width)]))
            guard max(gx, gy) >= 12 else { return .unknown }
            dx += gx
            dy += gy
            light += value
          }
        }
        guard min(dx, dy) >= 64 * 5, (64 * 40...64 * 220).contains(light) else { return .unknown }
      }
    }
    return .unchanged(reference: projected)
  }
}
