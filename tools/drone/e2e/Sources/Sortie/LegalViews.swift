import DroneKit
import DroneSimulated
import Foundation

/// Reachable v1. Static rectangular homes only. No planner grid, map or poses from the flight.
struct LegalViews {
  struct Region {
    var lo, hi: P
    var centre: P { (lo + hi) / 2 }
    func contains(_ p: P) -> Bool { (p - lo).min() >= 0 && (hi - p).min() >= 0 }
    func corners() -> [P] {
      (0..<8).map { i in
        P(i & 1 == 0 ? lo.x : hi.x, i & 2 == 0 ? lo.y : hi.y, i & 4 == 0 ? lo.z : hi.z)
      }
    }

    // Partition the difference into at most six disjoint open boxes.
    func subtract(_ block: Region) -> [Region] {
      if (block.hi - lo).min() <= 0 || (hi - block.lo).min() <= 0 { return [self] }
      var rest = self
      var pieces = [Region]()
      for i in 0..<3 {
        if rest.lo[i] < block.lo[i] {
          var piece = rest
          piece.hi[i] = block.lo[i]
          pieces.append(piece)
          rest.lo[i] = piece.hi[i]
        }
        if rest.hi[i] > block.hi[i] {
          var piece = rest
          piece.lo[i] = block.hi[i]
          pieces.append(piece)
          rest.hi[i] = piece.lo[i]
        }
      }
      return pieces
    }

    func adjacent(_ other: Region) -> Bool {
      var shared = 0
      for i in 0..<3 {
        let width = min(hi[i], other.hi[i]) - max(lo[i], other.lo[i])
        if width < 0 { return false }
        if width == 0 { shared += 1 }
      }
      return shared == 1
    }

    func halves() -> [Region] {
      let size = hi - lo
      let axis = size.x == size.max() ? 0 : size.y == size.max() ? 1 : 2
      var a = self
      var b = self
      a.hi[axis] = centre[axis]
      b.lo[axis] = centre[axis]
      return [a, b]
    }
  }

  let regions: [Region]
  let boxes: [SimBox]
  let interior: Region
  static let hull = SimulatedWorld.profile.halfExtents + 0.08

  init(_ world: SimulatedWorld, mission: Mission) throws {
    let a = world.space.outline[0]
    let b = world.space.outline[2]
    let room = world.space.outline.map { SIMD2($0.x, max($0.y, world.doorway?.z ?? $0.y)) }
    guard world.home < 8, world.slope == 0, mission.isConfirmed, mission.avoid.isEmpty,
      mission.mayFly.count == 1, let area = mission.mayFly.first,
      [world.space.outline, room].contains(area.outline), area.floor == nil, area.ceiling == nil
    else { throw DroneFailure.refused("Reachable v1 requires a confirmed static home") }
    let h = Self.hull
    // Same strict circumradius, outline error and height epsilon as Mission.allows.
    let inset = hypot(h.x, h.z) + area.error + 1e-7
    let bounds = Region(lo: P(a.x, 0, a.y), hi: P(b.x, world.space.ceiling, b.y))
    interior = bounds
    let ceiling = min(world.space.ceiling, mission.heightLimit)
    let space = Region(
      lo: P(a.x + inset, h.y, area.outline[0].y + inset),
      hi: P(b.x - inset, ceiling - h.y - 1e-7, b.y - inset))
    let launch = world.launch.position
    let start = launch + P(0, 1.2, 0)
    boxes = world.boxes
    guard mission.allows(from: launch, to: start, halfExtents: h),
      !world.boxes.dropFirst().contains(where: {
        $0.intersects(from: launch, to: start, halfExtents: h)
      })
    else {
      regions = []
      return
    }
    var pieces = [space]
    for box in world.boxes.dropFirst() {
      let block = Region(lo: box.low - h, hi: box.high + h)
      pieces = pieces.flatMap { $0.subtract(block) }
    }
    var queue = pieces.filter { $0.contains(start) }
    pieces.removeAll { $0.contains(start) }
    var i = 0
    while i < queue.count {
      let piece = queue[i]
      i += 1
      pieces.removeAll {
        if !piece.adjacent($0) { return false }
        queue.append($0)
        return true
      }
    }
    regions = queue
  }

  enum Status: UInt8 { case paired, impossible, unresolved }
  static let cosine = cos(15 * Double.pi / 180)
  static let upper = sin(
    min(
      .pi / 2,
      SimulatedWorld.profile.gimbalRange.upperBound
        + atan(0.5 / SimulatedWorld.lens.fy)))

  func exposed(_ p: P, _ n: P) -> Bool {
    let q = p + n * 0.00001
    return interior.contains(q) && !boxes.contains { $0.intersects(from: q, to: q) }
  }

  /// For a patch that fails the initial witnesses, refine the possible camera
  /// boxes. A convex obstacle's shadow is convex, so eight blocked corners
  /// with the SAME blocker exclude an entire region. A cone containing all
  /// corner rays also contains all interior rays.
  func status(_ p: P, _ n: P, gsd: Double? = nil) -> Status {
    guard exposed(p, n) else { return .impossible }
    let start = p + n * 0.00001
    let focal = SimulatedWorld.lens.fx * 3840
    let radius = gsd.map { $0 * focal } ?? 5
    let objects = boxes.filter { $0.distance(from: p) <= radius + 0.001 }
    let directions = DirectionIndex()
    func tryPoint(_ q: P) -> Bool {
      let v = q - p
      let length = v.norm
      guard length >= 0.35, length <= radius, -v.y < Self.upper * length else { return false }
      if let gsd {
        guard Footprint.gsd(ray: v, normal: n, focal: focal) <= gsd else { return false }
      } else if (v * n).sum() <= 0.15 * length {
        return false
      }
      let ray = v / length
      guard !objects.contains(where: { $0.intersects(from: start, to: q) }) else { return false }
      if directions.paired(ray, Self.cosine) { return true }
      directions.append(ray)
      return false
    }
    for r in regions where tryPoint(r.centre) { return .paired }
    var possible = regions
    while !possible.isEmpty {
      let rays = DirectionIndex()
      var couldPair = false
      var next = [Region]()
      for r in possible {
        let near = p.clamped(lowerBound: r.lo, upperBound: r.hi) - p
        let minimum = max(near.norm, 0.35)
        guard minimum <= radius else { continue }
        let c = r.corners()
        let dot = c.map { (($0 - p) * n).sum() }.max()!
        if let gsd {
          if dot * gsd * focal < minimum * minimum { continue }
        } else if dot <= 0.15 * minimum {
          continue
        }
        if c.allSatisfy({ ($0 - p).norm < 0.35 }) { continue }
        if objects.contains(where: { box in c.allSatisfy { box.intersects(from: start, to: $0) } })
        {
          continue
        }
        for q in c {
          if tryPoint(q + (r.centre - q) * 1e-6) { return .paired }
          if !couldPair {
            let ray = (q - p) / (q - p).norm
            if rays.paired(ray, Self.cosine) { couldPair = true }
            rays.append(ray)
          }
        }
        next.append(r)
      }
      if !couldPair { return .impossible }
      if next.allSatisfy({ ($0.hi - $0.lo).max() <= 0.01 }) { return .unresolved }
      possible = next.flatMap { ($0.hi - $0.lo).max() > 0.01 ? $0.halves() : [$0] }
    }
    return .impossible
  }
}

// From DroneExplore/Offline/Directions.swift at bc56ed1bd.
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
