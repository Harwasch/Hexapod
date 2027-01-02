// Exact index for the two existential dot-product tests in LegalViews.
// Split a fixed cube so inserting a sweep of sorted rays cannot leave
// the last leaf with most of the samples. Leaves use the pinned predicate.
final class DirectionIndex {
  private var lo = P(repeating: Double.infinity)
  private var hi = P(repeating: -Double.infinity)
  private var minimumSquared = Double.infinity
  private var points = [P]()
  private var children = [DirectionIndex]()
  private let level: Int
  private let centre: P
  private let axis: Int
  init(level: Int = 0, centre: P = .zero) {
    self.level = level
    self.centre = centre
    axis = level % 3
  }

  private func side(_ p: P) -> Int { p[axis] < centre[axis] ? 0 : 1 }

  func append(_ p: P) {
    let squared = (p * p).sum()
    minimumSquared = min(minimumSquared, squared)
    for i in 0..<3 {
      lo[i] = min(lo[i], p[i])
      hi[i] = max(hi[i], p[i])
    }
    if !children.isEmpty {
      children[side(p)].append(p)
    } else {
      points.append(p)
      if points.count == 64 && level < 45 {
        var offset = P.zero
        offset[axis] = 1 / Double(2 << (level / 3))
        children = [
          DirectionIndex(level: level + 1, centre: centre - offset),
          DirectionIndex(level: level + 1, centre: centre + offset),
        ]
        for q in points { children[side(q)].append(q) }
        points = []
      }
    }
  }

  func paired(_ ray: P, _ limit: Double) -> Bool {
    if children.isEmpty && points.count < 64 {
      return points.contains { ($0 * ray).sum() <= limit }
    }
    // For x in this box, 2 x⋅r = |x|² + |r|² - |x-r|².
    // On unit inputs each component is <= 1 in magnitude up to
    // roundoff. Use a loose guard band (> 32 operations on magnitudes
    // <= 16) for pruning only, never to qualify a pair.
    var far = P.zero
    for i in 0..<3 {
      far[i] = max(abs(ray[i] - lo[i]), abs(ray[i] - hi[i]))
    }
    let lower = minimumSquared + (ray * ray).sum() - (far * far).sum()
    if lower > 2 * limit + 1024 * Double.ulpOfOne { return false }
    if children.isEmpty { return points.contains { ($0 * ray).sum() <= limit } }
    return children[0].paired(ray, limit) || children[1].paired(ray, limit)
  }
}
