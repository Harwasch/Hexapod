import DroneKit
import Foundation

/// Project a whole voxel through every allowed capture pose. The projected
/// rectangle must be bracketed by valid samples, including along its edges.
/// This is a range-image test. It cannot detect objects between samples.
struct Footprint {
  let view: DepthView
  let right, down, forward: Point
  let extent: Point
  let radius, bound: Double

  init(_ view: DepthView, side: Double, bound: Double) {
    self.view = view
    self.bound = bound
    radius = side * sqrt(3) / 2
    right = view.camera.rotate(Point(1, 0, 0))
    down = view.camera.rotate(Point(0, -1, 0))
    forward = view.camera.rotate(Point(0, 0, -1))
    func spread(_ axis: Point) -> Double {
      (abs(axis.x) + abs(axis.y) + abs(axis.z)) * (side / 2)
    }
    extent = Point(spread(right), spread(down), spread(forward))
  }

  // DepthView has no tighter certified heading bound. Allow the full
  // heading discrepancy accepted by FlightGuard.headingConsistent.
  static let headingChord = 2 * sin(0.15 / 2)

  func covered(_ offset: Point, by sample: (Int, Double) -> Bool) -> Bool {
    let margin = bound + Self.headingChord * (offset.length + radius)
    let d = (offset * forward).sum()
    let near = d - extent.z - margin
    let far = d + extent.z + margin
    guard near > 0 else { return false }
    let lens = view.lens
    func interval(_ x: Double, _ e: Double, _ f: Double, _ c: Double, _ n: Int)
      -> ClosedRange<Int>?
    {
      let a = x - e - margin, b = x + e + margin
      let low = (c + f * a / (a < 0 ? near : far)) * Double(n) - 0.5
      let high = (c + f * b / (b > 0 ? near : far)) * Double(n) - 0.5
      guard low >= 0, high <= Double(n - 1) else { return nil }
      return Int(low)...Int(ceil(high))
    }
    guard let xs = interval((offset * right).sum(), extent.x, lens.fx, lens.cx, view.width),
      let ys = interval((offset * down).sum(), extent.y, lens.fy, lens.cy, view.height)
    else { return false }
    let minimum = far / (1 - 2 * view.relativeError)
    for y in ys {
      for x in xs where !sample(y * view.width + x, minimum) { return false }
    }
    return true
  }
}

/// A translation along the same line of sight adds no lateral evidence.
/// Test the baseline on both bearings, after both position allowances.
struct Crossing: Sendable {
  let origin: Point
  let error: Double

  func separated(from other: Self, at point: Point, by minimum: Double = 0.18) -> Bool {
    let delta = origin - other.origin
    for camera in [self, other] {
      let direction = point - camera.origin
      guard direction.length > camera.error else { return false }
      let axis = direction / direction.length
      let sideways = delta - axis * (delta * axis).sum()
      guard sideways.length >= minimum + error + other.error else { return false }
    }
    return true
  }
}

struct Crossings: Sendable {
  let first: Crossing
  let weak: Bool
  var second: Crossing?
}
