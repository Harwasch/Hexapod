import DroneKit
import Foundation

struct Camera {
  let origin, right, down, look: V
  init(_ p: Pose) {
    let q = p.rotation
    let x = q.x
    let y = q.y
    let z = q.z
    let w = q.w
    origin = p.position
    right = V(1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y))
    down = -V(2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x))
    look = -V(2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y))
  }
  func local(_ p: V) -> V {
    let d = p - origin
    return V((right * d).sum(), (down * d).sum(), (look * d).sum())
  }
}

private func grain(_ u: Double, _ v: Double, _ seed: UInt64) -> Double {
  var x = UInt64(bitPattern: Int64(floor(u))) &* 0x8da6_b343
  x ^= UInt64(bitPattern: Int64(floor(v))) &* 0xd816_3841
  x &+= seed
  x = (x ^ (x >> 16)) &* 0x45d9f3b
  return Double((x ^ (x >> 16)) & 255) / 255 - 0.5
}

extension SimBox {
  fileprivate func colour(_ p: V, axis: Int, seed: UInt64, calm: Bool = false) -> V {
    let u = axis == 0 ? p.z : p.x
    let v = axis == 1 ? p.z : p.y
    let coarse = grain(u * 4, v * 4, seed)
    let fine = grain(u * 17, v * 17, seed)
    var c = tint
    var k = 1.0
    switch finish {
    case .wire, .blank: return c
    case .plaster where calm: k += coarse * 0.02 + fine * 0.025
    case .textile where calm: k += coarse * 0.05 + fine * 0.12
    case .plaster:
      // Mottled limewash with flecks and alternating hand-printed motifs.
      k += coarse * 0.17 + fine * 0.23 + grain(u * 8, v * 8, seed) * 0.26
      if coarse < -0.28 && abs(u * 4 - floor(u * 4) - 0.5) + abs(v * 4 - floor(v * 4) - 0.5) < 0.26
      {
        k *= 0.48
      }
    case .oak:
      let x = u * 5
      let y = v * 0.91 + floor(x) * 0.37
      k += grain(x, y, seed) * 0.36 + grain(u * 80, v * 4, seed) * 0.18 + fine * 0.1
      if x - floor(x) < 0.02 || y - floor(y) < 0.006 { k *= 0.48 }
    case .textile: k += coarse * 0.22 + fine * 0.45
    case .glass: k += 0.12 * v + 0.09 * sin(9 * u + 3 * v)
    case .brass: k += 0.4 * sin(32 * u)
    case .enamel: k += fine * 0.12
    case .art:
      let r = hypot(u - 1.54, v - 1.54)
      if r < 0.21 {
        c = V(255, 178, 82)
      } else if v > 1.26 + 0.12 * sin(7 * u) {
        c = V(246, 228, 193)
      } else if v < 1.14 + 0.07 * cos(12 * u) {
        c = V(31, 61, 74)
      }
      k += fine * 0.14
    case .turf: k += coarse * 0.21 + fine * 0.55 + grain(55 * u, 55 * v, seed) * 0.35
    case .stone: k += coarse * 0.11 + fine * 0.27
    case .light: return c
    }
    // Diffuse skylight from the rear window and warm falloff toward the floor.
    let daylight = 0.15 * min(1, max(-1, p.z * 0.36 - p.x * 0.12))
    k *= (axis == 0 ? 0.77 : axis == 1 ? 0.98 : 0.89) + daylight
    if axis != 1 { k *= min(1, 0.67 + max(0, p.y) * 1.25) }
    return c * k
  }
}

/// Soft shadow under furniture and in corners, and the glow of the lamp.
private struct SoftLight {
  private let low, high: V
  private let stands: [SimBox]
  private let lamp: V?
  init(_ world: SimulatedWorld) {
    let a = world.space.outline[0]
    let b = world.space.outline[2]
    low = V(a.x, world.space.floor, world.doorway?.z ?? a.y)
    high = V(b.x, world.space.ceiling, b.y)
    stands = world.boxes.dropFirst().filter {
      $0.low.y < 0.05 && $0.high.y < 1.3 && $0.high.y > 0.05 && $0.finish != .plaster
        && ($0.high.x - $0.low.x) * ($0.high.z - $0.low.z) > 0.04
    }
    lamp = world.boxes.first { $0.finish == .light }.map { ($0.low + $0.high) / 2 }
  }
  func light(_ c: V, at p: V, axis: Int, on box: SimBox) -> V {
    if box.finish == .light { return V(255, 226, 168) }
    var k = 1.0
    for i in 0..<3 where i != axis {
      let gap = min(abs(p[i] - low[i]), abs(p[i] - high[i]))
      k -= 0.16 * exp(-gap / 0.22)
    }
    if axis == 1, p.y < 0.05 {
      var near = Double.infinity
      for other in stands where other != box {
        let x = max(0, other.low.x - p.x, p.x - other.high.x)
        let z = max(0, other.low.z - p.z, p.z - other.high.z)
        near = min(near, x * x + z * z)
      }
      k -= 0.34 * exp(-near.squareRoot() / 0.16)
    }
    var out = c * k
    if let lamp {
      let d = p - lamp
      out *= V(1, 1, 1) + V(0.30, 0.21, 0.08) * (1 / (1 + 1.4 * (d * d).sum()))
    }
    return out
  }
}

extension SimulatedWorld {
  /// Pixel centres at (column + 0.5, row + 0.5). Unknown sky depth is zero.
  public func render(
    camera: Pose, lens: Lens = SimulatedWorld.lens,
    width: Int = 480, height: Int = 270, time: Double = 0, rgb: Bool = true
  ) -> SpinScan.Keyframe {
    raster(camera, lens, width, height, time, rgb, true).0
  }

  public func depth(
    camera: Pose, lens: Lens = SimulatedWorld.lens,
    width: Int = 96, height: Int = 54, time: Double = 0
  ) -> DepthView {
    raster(camera, lens, width, height, time, false, false).0.depth
  }

  // Clip each front-facing quad once. For each covered row intersect pixel rays
  // with its world plane. Shade only the nearest surface after the depth pass.
  func raster(
    _ pose: Pose, _ lens: Lens, _ width: Int, _ height: Int,
    _ time: Double, _ rgb: Bool, _ shade: Bool
  ) -> (SpinScan.Keyframe, [Int]) {
    let cam = Camera(pose)
    let valid =
      (1...4096).contains(width) && (1...4096).contains(height)
      && width * height <= 8_388_608 && (0.001...100).contains(lens.fx)
      && (0.001...100).contains(lens.fy) && abs(lens.cx) <= 2 && abs(lens.cy) <= 2
      && (cam.origin * cam.origin).sum() < 1e6
      && abs((pose.rotation * pose.rotation).sum() - 1) < 0.001
    let w = valid ? width : 0
    let h = valid ? height : 0
    var z = [Float](repeating: 0, count: w * h)
    var faces = [Int](repeating: -1, count: w * h)
    var tints: [UInt32] = []
    var luma = [UInt8](repeating: 0, count: w * h)
    var pixels = [UInt8](repeating: 0, count: rgb ? 3 * w * h : 0)
    let fx = lens.fx * Double(w)
    let fy = lens.fy * Double(h)
    let cx = lens.cx * Double(w) - 0.5
    let cy = lens.cy * Double(h) - 0.5
    let dx = cam.right / fx
    let dy = cam.down / fy
    let start = cam.look - dx * cx - dy * cy
    if valid {
      for (id, box) in boxes.enumerated() {
        if box.finish == .wire { continue }
        if id == 0, slope != 0 {
          for y in 0..<h {
            for x in 0..<w {
              let ray = start + dx * Double(x) + dy * Double(y)
              let r = (cam.origin.y - slope * cam.origin.x) / (slope * ray.x - ray.y)
              let p = cam.origin + ray * r
              if r > 0, r < 1e4, abs(p.x) <= box.high.x, abs(p.z) <= box.high.z {
                z[y * w + x] = Float(r)
                faces[y * w + x] = 1
              }
            }
          }
          continue
        }
        for i in 0..<3 {
          let o = cam.origin[i]
          if o >= box.low[i] && o <= box.high[i] { continue }
          let plane = o < box.low[i] ? box.low[i] : box.high[i]
          let a = (i + 1) % 3
          let b = (i + 2) % 3
          var p = box.low
          p[i] = plane
          var corners = [cam.local(p)]
          p[a] = box.high[a]
          corners.append(cam.local(p))
          p[b] = box.high[b]
          corners.append(cam.local(p))
          p[a] = box.low[a]
          corners.append(cam.local(p))
          var poly: [SIMD2<Double>] = []
          func project(_ v: V) {
            poly.append(.init(cx + v.x * fx / v.z, cy + v.y * fy / v.z))
          }
          let near = 0.0001
          var prev = corners[3]
          for v in corners {
            if (prev.z >= near) != (v.z >= near) {
              project(prev + (v - prev) * ((near - prev.z) / (v.z - prev.z)))
            }
            if v.z >= near { project(v) }
            prev = v
          }
          if poly.count < 3 { continue }
          let lo = max(0, Int(ceil(poly.map(\.y).min()! - 1e-8)))
          let hi = min(h - 1, Int(floor(poly.map(\.y).max()! + 1e-8)))
          if lo > hi { continue }
          for y in lo...hi {
            var left = Double(w)
            var right = -1.0
            var last = poly.last!
            for v in poly {
              let t = (Double(y) - last.y) / (v.y - last.y)
              if -1e-10 <= t && t <= 1.0000000001 {
                let x = last.x + (v.x - last.x) * t
                left = min(left, x)
                right = max(right, x)
              }
              last = v
            }
            let x0 = max(0, Int(ceil(left - 1e-8)))
            let x1 = min(w - 1, Int(floor(right + 1e-8)))
            if x0 > x1 { continue }
            let base = start[i] + dy[i] * Double(y)
            for x in x0...x1 {
              let j = y * w + x
              let depth = Float((plane - o) / (base + dx[i] * Double(x)))
              if depth > 0 && depth < 1e4 && (z[j] == 0 || depth < z[j]) {
                z[j] = depth
                faces[j] = id * 3 + i
              }
            }
          }
        }
      }
      if let scanned {
        // The side of the block that was hit goes with the number, and its colour waits apart.
        tints = .init(repeating: 0, count: w * h)
        for y in 0..<h {
          for x in 0..<w {
            let j = y * w + x
            let ray = start + dx * Double(x) + dy * Double(y)
            guard let hit = scanned.hit(from: cam.origin, along: ray),
              z[j] == 0 || Float(hit.t) < z[j], hit.t > 0
            else { continue }
            z[j] = Float(hit.t)
            faces[j] = boxes.count * 3 + hit.axis
            tints[j] = hit.colour
          }
        }
      }
      // Distant, textured tree line outside the survey. A finite
      // background can support parallax. Rays above it stay unknown.
      let extent = space.outline[2]
      for y in 0..<h {
        for x in 0..<w where z[y * w + x] == 0 && scanned == nil {
          let ray = start + dx * Double(x) + dy * Double(y)
          let tx =
            ray.x == 0
            ? Double.infinity : ((ray.x > 0 ? 1.0 : -1.0) * (extent.x + 8) - cam.origin.x) / ray.x
          let tz =
            ray.z == 0
            ? Double.infinity : ((ray.z > 0 ? 1.0 : -1.0) * (extent.y + 8) - cam.origin.z) / ray.z
          let t = min(tx, tz)
          guard t.isFinite, t > 0, t < 1000 else { continue }
          let p = cam.origin + t * ray
          let crown = 12 + 2 * sin(0.6 * p.x + 0.35 * p.z) + grain(p.x, p.z, seed)
          if p.y >= -2, p.y < crown {
            z[y * w + x] = Float(t)
            faces[y * w + x] = -2
          }
        }
      }
      if shade {
        let soft = calm ? SoftLight(self) : nil
        for y in 0..<h {
          let base = start + dy * Double(y)
          for x in 0..<w {
            let j = y * w + x
            let f = faces[j]
            let p = cam.origin + (base + dx * Double(x)) * Double(z[j])
            var c = V(163, 209, 236)
            if scanned != nil, f < 0 { c = V(20, 20, 22) }
            if f >= boxes.count * 3 {
              let t = tints[j]
              c = V(Double(t >> 16 & 255), Double(t >> 8 & 255), Double(t & 255))
            } else if f >= 0 {
              let box = boxes[f / 3]
              c = box.colour(p, axis: f % 3, seed: seed, calm: calm)
              if let soft { c = soft.light(c, at: p, axis: f % 3, on: box) }
              c = c.clamped(lowerBound: .zero, upperBound: V(repeating: 255))
            }
            if f == -2 {
              let noise = grain(p.x * 2 + p.z * 2, p.y * 3, seed)
              c = V(75, 108, 81) * (1 + noise * 0.48)
            }
            if wind != .zero {
              let ray = base + dx * Double(x)
              let sun = (ray * V(0.8, 0.48, -0.36)).sum() / (ray * ray).sum().squareRoot()
              c += (V(255, 249, 232) - c) * pow(max(0, sun), 32)
            }
            luma[j] = UInt8(0.299 * c.x + 0.587 * c.y + 0.114 * c.z)
            if rgb {
              pixels[j * 3] = UInt8(c.x)
              pixels[j * 3 + 1] = UInt8(c.y)
              pixels[j * 3 + 2] = UInt8(c.z)
            }
          }
        }
      }
    }
    let picture = CameraFrame(
      time: time, width: w, height: h, luma: luma, rgb: rgb ? pixels : nil, lens: lens)
    var depth = DepthView(
      time: time, width: w, height: h, metres: z, lens: lens, camera: pose, relativeError: 0)
    depth.positionBound = 0
    return (.init(picture: picture, depth: depth), faces)
  }
}
