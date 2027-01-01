import DroneKit
import Foundation

/// A sampled ray only nominates a cell. Require the entire pose-expanded
/// voxel to project inside supported pixels, in front of every lower return.
/// This is conditional on the sensor resolving objects within a pixel.
struct CellProof {
  let view: DepthView
  let right, down, forward: Point
  let extent: Point
  let ranges: ClearRanges?

  init(_ view: DepthView, error: Double, ranges: ClearRanges?) {
    self.view = view
    self.ranges = ranges
    right = view.camera.rotate([1, 0, 0])
    down = view.camera.rotate([0, -1, 0])
    forward = view.camera.rotate([0, 0, -1])
    func span(_ v: Point) -> Double {
      (abs(v.x) + abs(v.y) + abs(v.z)) * (Key.size / 2 + error)
    }
    extent = Point(span(right), span(down), span(forward))
  }

  func covers(_ key: Key, allowRanges: Bool) -> Bool {
    // The phone matcher has measured wrong-surface outliers beyond two sigma.
    // A scale check cannot certify its endpoints. Keep these returns as vetoes.
    guard !view.pictureOnly else { return false }
    let p = key.centre - view.camera.position
    let z = (p * forward).sum()
    let near = z - extent.z
    let far = z + extent.z
    guard near > 0 else { return false }
    func pixels(_ a: Double, _ e: Double, _ f: Double, _ c: Double, _ n: Int) -> ClosedRange<Int>? {
      let lo = (c + f * (a - e) / (a < e ? near : far)) * Double(n)
      let hi = (c + f * (a + e) / (a > -e ? near : far)) * Double(n)
      guard lo >= 0, hi >= lo, hi < Double(n) else { return nil }
      return Int(lo)...Int(hi)
    }
    let k = view.lens
    guard let xs = pixels((p * right).sum(), extent.x, k.fx, k.cx, view.width),
      let ys = pixels((p * down).sum(), extent.y, k.fy, k.cy, view.height)
    else { return false }
    let scale = 1 - 2 * view.relativeError
    for y in ys {
      for x in xs {
        let i = y * view.width + x
        let value = Double(view.metres[i])
        if value > 0, value <= 12 {
          guard value * scale > far else { return false }
        } else {
          guard value == 0, allowRanges, let ranges,
            (0.85...1).contains(ranges.confidence[i]),
            ranges.metres[i].isFinite, min(6, Double(ranges.metres[i]) * scale) > far
          else { return false }
        }
      }
    }
    return true
  }
}

extension Volume {
  /// All support votes come from the tapped exposure. No sweep camera pose
  /// contributes to this comparison. A high return can still veto the pad.
  mutating func measurePlacement(_ d: DepthView, floor: Double) {
    localSupport = true
    measuredPad = floor
    let k = d.lens
    guard !d.pictureOnly, d.camera.sane, k.calibrated, (0.04...10).contains(k.fx), (0.04...10).contains(k.fy),
      (0...1).contains(k.cx), (0...1).contains(k.cy),
      (1...4096).contains(d.width), (1...4096).contains(d.height),
      d.metres.count == d.width * d.height, (0...0.25).contains(d.relativeError)
    else { return }
    // Estimate the datum outside the hull from all four quadrants. The
    // room datum can veto a different storey/step but cannot grant support.
    var samples = [(Point, Double)]()
    var ring = [[Double]](repeating: [], count: 4)

    for i in d.metres.indices {
      let z = Double(d.metres[i])
      guard (0.15...10).contains(z) else { continue }
      let u = (Double(i % d.width) + 0.5) / Double(d.width)
      let v = (Double(i / d.width) + 0.5) / Double(d.height)
      let ray = d.camera.rotate([(u - k.cx) / k.fx, (k.cy - v) / k.fy, -1])
      guard ray.y < -0.55 * ray.length else { continue }
      let p = d.camera.position + z * ray
      let error = 2 * d.relativeError * z * abs(ray.y)
      samples.append((p, error))
      let delta = p - launch
      // Keep only the centre of each quadrant. One sliver across an axis cannot support both sides.
      if (0.18...0.35).contains(hypot(delta.x, delta.z)), error < 0.04,
        min(abs(delta.x), abs(delta.z)) >= 0.5 * max(abs(delta.x), abs(delta.z))
      {
        ring[(delta.x < 0 ? 1 : 0) + (delta.z < 0 ? 2 : 0)].append(p.y)
      }
    }
    guard ring.allSatisfy({ $0.count >= 3 }) else { return }
    let heights = ring.map { $0.sorted()[$0.count / 2] }.sorted()
    let level = (heights[1] + heights[2]) / 2
    guard abs(level - floor) < 0.04, heights[3] - heights[0] < 0.04 else { return }
    measuredPad = level
    var counts = [Key: Int]()
    for (p, error) in samples {
      let key = Key(p).column
      if abs(p.y - level) + error < 0.04 {
        counts[key, default: 0] += 1
      } else if p.y > level + 0.04 && p.y < level + Key.size + 0.04 {
        padObstacle.insert(key)
      }
    }
    for (key, count) in counts where count >= 3 {
      pad.insert(key)
      floorReturns.insert(key)
    }
  }
}
