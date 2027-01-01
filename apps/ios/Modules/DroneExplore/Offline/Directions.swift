// Exact index for the two existential dot-product tests in LegalViews.
// The minimum component product over each axis is a lower bound for
// that component in every stored dot product. Keep the same SIMD sum.
// Nonfinite inputs cannot be pruned. Leaves use the original predicate.
final class DirectionIndex {
  private var lo = P(repeating: Double.infinity)
  private var hi = P(repeating: -Double.infinity)
  private var points = [P]()
  private var children = [DirectionIndex]()
  private let level: Int
  private var axis = 0
  private var split = 0.0
  init(level: Int = 0) { self.level = level }

  func append(_ p: P) {
    for i in 0..<3 {
      lo[i] = min(lo[i], p[i])
      hi[i] = max(hi[i], p[i])
    }
    if !children.isEmpty {
      children[p[axis] < split ? 0 : 1].append(p)
    } else {
      points.append(p)
      if points.count == 64 && level < 24 {
        let range = hi - lo
        axis = range.x == range.max() ? 0 : range.y == range.max() ? 1 : 2
        split = (hi[axis] + lo[axis]) / 2
        guard split > lo[axis] else { return }
        children = [DirectionIndex(level: level + 1), DirectionIndex(level: level + 1)]
        for q in points { children[q[axis] < split ? 0 : 1].append(q) }
        points = []
      }
    }
  }
  func paired(_ ray: P, _ limit: Double) -> Bool {
    if !children.isEmpty {
      var corner = lo
      for i in 0..<3 where ray[i] < 0 { corner[i] = hi[i] }
      if (corner * ray).sum() > limit { return false }
      return children[0].paired(ray, limit) || children[1].paired(ray, limit)
    }
    return points.contains { ($0 * ray).sum() <= limit }
  }
}
