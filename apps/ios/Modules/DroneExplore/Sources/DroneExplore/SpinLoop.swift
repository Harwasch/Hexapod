import Foundation

/// Planning only. The tracker does not expose its calibrated distance or
/// gain state over the explorer seam. Start with zero calibration and
/// estimate the gain term only after an observed circuit. No position
/// bound or map evidence changes on reaching a waypoint.
struct SpinLoop {
  private var rate = 0.03
  private var last: Point?
  private var distance = 0.0
  private var start = 0.0
  private var peak = 0.0
  private var count = 0
  private(set) var active = false

  // DroneTrack 70fe4e803, Chain::growth. Charge the entire starting
  // sigma as shared gain and allow only a sub-30 cm camera prediction.
  static func range(bound: Double, rate: Double) -> Double {
    guard (0..<0.30).contains(bound), (0.003...0.03).contains(rate) else { return 0 }
    var low = 0.0
    var high = 100.0
    for _ in 0..<20 {
      let d = (low + high) / 2
      let sigma = bound / 3 + rate * d
      if sigma * sigma + 0.00012 * d < 0.01 { low = d } else { high = d }
    }
    return low
  }

  mutating func observe(_ p: Point, bound: Double) {
    guard active, let last, p.sane, bound.isFinite, bound >= 0 else { return }
    peak = max(peak, bound)
    let d = (p - last).length
    if d > max(0.16, 2 * bound) {
      distance += d
      self.last = p
    }
  }

  mutating func finish() {
    if active && distance > 1 {
      rate = min(0.03, max(0.003, (peak - start) / (3 * distance)))
    }
    active = false
  }

  mutating func plan(
    at p: Point, home: Point, toward goal: Flat, bound: Double,
    clear: (Point, Point) -> Bool
  ) -> [Flat] {
    guard !active, p.sane, home.sane, (p - home).length <= 0.4,
      goal.x.isFinite, goal.y.isFinite
    else { return [] }
    let axis = goal - home.flat
    let norm = (axis * axis).sum().squareRoot()
    guard norm.isFinite, norm > 0.5 else { return [] }
    let along = axis / norm
    let cross = Flat(-along.y, along.x)
    // Two radial legs plus the chord, with allowance for starting off centre.
    let budget = Self.range(bound: bound, rate: rate) - (p - home).length
    var r = min(norm, budget / 2.8)
    while r > 0.45 {
      for sign in [1.0, -1.0] {
        let side = sign * (count.isMultiple(of: 2) ? 1 : -1)
        let a = home.flat + r * along
        let b = home.flat + r * (0.8 * along + (0.6 * side) * cross)
        let q = Point(a.x, home.y, a.y)
        let t = Point(b.x, home.y, b.y)
        guard clear(p, q), clear(q, t), clear(t, home), clear(q, home) else { continue }
        active = true
        start = bound
        peak = bound
        distance = 0
        last = p
        count += 1
        return [a, b, home.flat]
      }
      r *= 0.75
    }
    return []
  }
}
