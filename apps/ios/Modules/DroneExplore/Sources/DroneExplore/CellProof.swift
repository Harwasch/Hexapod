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
    right = view.camera.rotate([1,0,0])
    down = view.camera.rotate([0,-1,0])
    forward = view.camera.rotate([0,0,-1])
    func span(_ v: Point) -> Double {
      (abs(v.x)+abs(v.y)+abs(v.z)) * (Key.size/2 + error)
    }
    extent = Point(span(right),span(down),span(forward))
  }

  func covers(_ key: Key, allowRanges: Bool) -> Bool {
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
    guard let xs = pixels((p*right).sum(), extent.x, k.fx, k.cx, view.width),
      let ys = pixels((p*down).sum(), extent.y, k.fy, k.cy, view.height)
    else {return false}
    let scale = 1 - 2 * view.relativeError
    for y in ys {
      for x in xs {
        let i = y * view.width + x
        let value = Double(view.metres[i])
        if value > 0, value <= 12 {
          guard value * scale > far else {return false}
        } else {
          guard value == 0, allowRanges, let ranges,
            (0.85...1).contains(ranges.confidence[i]),
            ranges.metres[i].isFinite, min(6,Double(ranges.metres[i])*scale) > far else {return false}
        }
      }
    }
    return true
  }
}
