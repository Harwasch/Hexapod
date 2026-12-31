import DroneKit
import Foundation

extension SimulatedWorld {
  /// A handheld sweep, including floor and ceiling tilts. Use an odd decimation
  /// so each range sample has exactly the same ray as its source colour pixel.
  public func spinScan(range: Double = 5, rgb: Bool = true, extended: Bool = false) -> SpinScan {
    var scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: launch)
    var rng = Noise(state: seed)
    let lens = Self.lens
    let w = 96
    let h = 54
    var pitches = [0.0, -0.86, 0.86, -Double.pi / 2, Double.pi / 2]
    // Look back across the full take-off shaft from just outside it.
    // Downward pictures over its centre do not cover its top corners.
    if extended { pitches.append(-0.32) }
    for tilt in pitches {
      for i in 0..<(abs(tilt) > 1 && !(extended && tilt < 0) ? 1 : 8) {
        let yaw = Double(i) * Double.pi / 4
        let radius = tilt == -0.32 ? -0.94 : extended && tilt > -1 ? 0.32 : 0.10
        let pose = Self.pose(
          at: launch.position - V(0, Self.profile.halfExtents.y, 0)
            + V(radius * sin(yaw), (tilt < 0 ? (extended ? 2.05 : 1.78) : 1.38), -radius * cos(yaw)),
          yaw: yaw, pitch: tilt)
        if radius < 0,
          boxes.dropFirst().contains(where: {
            $0.intersects(
              from: launch.position + V(0, 1, 0), to: pose.position, halfExtents: V(repeating: 0.14)
            )
          })
        {
          continue
        }
        let cam = Camera(pose)
        let time = Double(scan.keyframes.count) * 0.5
        let (view, faces) = raster(pose, lens, 480, 270, time, rgb, true)
        var ranges = [Float](repeating: 0, count: w * h)
        var indices = [UInt32](repeating: .max, count: w * h)
        var values = [Float](repeating: 0, count: w * h)
        for y in 0..<h {
          for x in 0..<w {
            let j = y * w + x
            let k = (5 * y + 2) * 480 + 5 * x + 2
            let d = Double(view.depth.metres[k])
            if extended, d > 5, d < 25, rng.sample() > -0.75 {
              ranges[j] = Float(min(5.4, d * 0.85))
            }
            guard d > 0, faces[k] >= 0, rng.sample() > -0.90 else { continue }
            let material = boxes[faces[k] / 3].finish
            if material == .glass && rng.sample() < 0.65 { continue }
            let u = ((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx
            let v = ((Double(y) + 0.5) / Double(h) - lens.cy) / lens.fy
            let ray = cam.look + cam.right * u + cam.down * v
            guard d * (ray * ray).sum().squareRoot() <= min(5, range), range.isFinite else {
              continue
            }
            let z = d * (1 + 0.012 * rng.sample())
            values[j] = Float(z)
            indices[j] = UInt32(scan.vertices.count)
            scan.vertices.append(SIMD3<Float>(cam.origin + ray * z))
            if x > 0 && y > 0 {
              func triangle(_ a: Int, _ b: Int, _ c: Int) {
                guard min(values[a], values[b], values[c]) > 0,
                  max(values[a], values[b], values[c]) - min(values[a], values[b], values[c]) < 0.12
                else { return }
                scan.triangles.append(contentsOf: [indices[a], indices[b], indices[c]])
              }
              triangle(j - w - 1, j - 1, j)
              triangle(j - w - 1, j, j - w)
            }
          }
        }
        var depth = DepthView(
          time: time, width: w, height: h, metres: values, lens: lens,
          camera: pose, relativeError: 0.008)
        depth.positionBound = 0
        if extended {
          depth.clearRanges = ClearRanges(
            metres: ranges, confidence: .init(repeating: 0.9, count: ranges.count))
        }
        scan.keyframes.append(.init(picture: view.picture, depth: depth))
      }
    }
    return scan
  }
}
