import DroneKit
import Foundation

extension SimulatedWorld {
  /// Assumed handheld drift, pending measured ARKit sweeps. The launch
  /// mark defines the local origin. Images stay at the physical pose.
  public func phonePose(_ pose: Pose, time: Double) -> Pose {
    let phase = Double(seed % 997) * 1.31
    let t = min(60, max(0, time))
    let offset = V(sin(phase), 0.3 * cos(0.7 * t + phase), cos(phase)) * (Trial.value("spin_offset") + Trial.value("spin_drift") * t)
    let half = 0.0004 * sin(t + phase) + 0.00006 * t * cos(phase)
    let q = pose.rotation
    let rotated = q * cos(half) + SIMD4(q.z, q.w, -q.x, -q.y) * sin(half)
    return Pose(position: pose.position + offset, rotation: rotated)
  }

  /// Lowering the phone to a pad is part of the sweep. Apply the same
  /// registration drift, assumed 1.2% range noise and 5% missing rays.
  public func phoneDepth(camera: Pose, time: Double) -> DepthView {
    var d = depth(camera: camera, width: 96, height: 54, time: time)
    var rng = Noise(state: seed ^ time.bitPattern)
    for i in d.metres.indices {
      let u = ((Double(i % 96) + 0.5) / 96 - d.lens.cx) / d.lens.fx
      let v = ((Double(i / 96) + 0.5) / 54 - d.lens.cy) / d.lens.fy
      let scale = sqrt(1 + u * u + v * v)
      let inRange = Double(d.metres[i]) * scale <= 5
      d.metres[i] *= inRange && rng.sample() > -0.90 ? Float(Trial.value("spin_scale") * (1 + Trial.value("spin_noise") * rng.sample())) : 0
      if Double(d.metres[i]) * scale > 5 { d.metres[i] = 0 }
    }
    d.camera = phonePose(camera, time: time)
    d.relativeError = 0.012
    d.positionBound = 0.012 + 0.001 * max(0, time)
    return d
  }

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
        let time = Double(scan.keyframes.count) * 0.5
        let registration = phonePose(pose, time: time)
        let cam = Camera(registration)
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
            let z = d * (Trial.value("spin_scale") * (1 + Trial.value("spin_noise") * rng.sample()))
            guard z * (ray * ray).sum().squareRoot() <= min(5, range) else { continue }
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
          camera: registration, relativeError: 0.012)
        depth.positionBound = 0.012 + time * 0.001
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
