import DroneKit
import Foundation

/// A vertical word per horizontal sample in the active survey layer.
/// Use only measured lower bounds. Project the whole uncertainty box into
/// the image, including its corners. A sky hole vetoes that observation.
struct SurveyGrid: Sendable {
  static let cell = 0.32
  struct Column: Sendable {
    var witness = 0
    var once: UInt64 = 0
    var open: UInt64 = 0
    var blocked: UInt64 = 0
  }
  let base: Double
  let levels: Int
  var columns = [Int64: Column]()
  var last: Point?
  var time = -Double.infinity
  var failed = false
  var origins = [Crossing]()

  init(_ space: ScanSpace) {
    base = space.floor
    levels = min(64, Int(ceil((space.ceiling - space.floor) / Self.cell)))
  }
  static func id(_ x: Int, _ z: Int) -> Int64 {
    (Int64(x) << 32) | Int64(UInt32(truncatingIfNeeded: z))
  }
  static func bin(_ v: Double) -> Int { Int(floor(v / cell)) }

  func covers(_ lo: Point, _ hi: Point) -> Bool {
    guard lo.sane, hi.sane, (hi - lo).min() >= 0, (hi - lo).max() < 200 else { return false }
    let low = Self.bin(lo.y - base)
    let high = Self.bin(hi.y - base)
    guard !failed, low >= 0, high < levels, low <= high else { return false }
    let mask = (UInt64.max << low) & (UInt64.max >> (63 - high))
    for x in Self.bin(lo.x)...Self.bin(hi.x) {
      for z in Self.bin(lo.z)...Self.bin(hi.z) {
        guard let v = columns[Self.id(x, z)], v.open & mask == mask, v.blocked & mask == 0 else {
          return false
        }
      }
    }
    return true
  }

  // The coarse floor need not align with the fine grid. Revoke every
  // overlapping layer, including cells proved before the warning.
  mutating func obstruct(_ key: Key) {
    let r = Key.size / 2
    let p = key.centre
    obstruct(Point(p.x, p.y - r, p.z))
    obstruct(Point(p.x, (p.y + r).nextDown, p.z))
  }

  mutating func obstruct(_ p: Point) {
    let y = Self.bin(p.y - base)
    guard y >= 0, y < levels else { return }
    let id = Self.id(Self.bin(p.x), Self.bin(p.z))
    columns[id, default: Column()].blocked |= 1 << y
  }

  mutating func observe(_ view: DepthView, spin: Bool) {
    let w = view.width
    let h = view.height
    let pose = view.camera
    let centre = pose.position
    guard let bound = view.positionBound, (0...2).contains(bound),
      (1...256).contains(w), (1...192).contains(h), spin || view.time > time
    else { return }
    if !spin { time = view.time }
    let dx = pose.rotate(Point(1, 0, 0))
    let dy = pose.rotate(Point(0, -1, 0))
    let dz = pose.rotate(Point(0, 0, -1))
    let lens = view.lens
    let fx = Double(w) * lens.fx
    let fy = Double(h) * lens.fy
    let cx = Double(w) * lens.cx
    let cy = Double(h) * lens.cy
    let step = Self.cell
    // New direct hits always revoke old air, including during a hover.
    for i in view.metres.indices {
      let d = Double(view.metres[i])
      guard d > 0, d <= 32 else { continue }
      let ray = dz + dx * ((Double(i % w) + 0.5 - cx) / fx) + dy * ((Double(i / w) + 0.5 - cy) / fy)
      let hit = centre + ray * d
      let r = ray * (2 * d * view.relativeError)
      let a = max(0, Self.bin(hit.y - base - abs(r.y) - bound))
      let b = min(levels - 1, Self.bin(hit.y - base + abs(r.y) + bound))
      guard a <= b else { continue }
      let mask = (UInt64.max << a) & (UInt64.max >> (63 - b))
      let rx = abs(r.x) + bound
      let rz = abs(r.z) + bound
      for x in Self.bin(hit.x - rx)...Self.bin(hit.x + rx) {
        for z in Self.bin(hit.z - rz)...Self.bin(hit.z + rz) {
          columns[Self.id(x, z), default: Column()].blocked |= mask
        }
      }
    }
    guard let rays = view.clearRanges, rays.metres.count == w * h,
      rays.confidence.count == w * h
    else { return }
    if let last, (last - centre).length < 0.38 { return }
    last = centre
    let crossing = Crossing(origin: centre, error: bound)
    origins.append(crossing)
    let footprint = Footprint(view, side: step, bound: bound)
    let radius = step / 2 + bound
    func spread(_ v: Point) -> Double { (abs(v.x) + abs(v.y) + abs(v.z)) * radius }
    let ez = spread(dz)
    let reach = min(
      56.0, Double(rays.metres.filter { $0.isFinite && $0 > 0 && $0 <= 100 }.max() ?? 0))
    guard reach > 0 else { return }
    let L = Self.bin(centre.x - reach)
    let R = Self.bin(centre.x + reach)
    let T = Self.bin(centre.z - reach)
    let B = Self.bin(centre.z + reach)
    let maxHeight = step * Double(levels)
    let depths = rays.metres.indices.map { i -> Float in
      guard (0.85...1).contains(rays.confidence[i]), (0...100).contains(rays.metres[i]) else {
        return 0
      }
      return rays.metres[i]
    }
    for x in L...R {
      let px = (Double(x) + 0.5) * step - centre.x
      for z in T...B {
        let pz = (Double(z) + 0.5) * step - centre.z
        guard px * px + pz * pz < reach * reach else { continue }
        let q = Point(px, base + step * 0.5 - centre.y, pz)
        let u = (q * dx).sum()
        let v = (q * dy).sum()
        let d = (q * dz).sum()
        let farDepth = min(reach, d + max(0, dz.y * maxHeight))
        guard farDepth > ez, d + min(0, dz.y * maxHeight) < reach,
          abs(u) <= farDepth * max(cx, Double(w) - cx) / fx + abs(dx.y) * maxHeight,
          abs(v) <= farDepth * max(cy, Double(h) - cy) / fy + abs(dy.y) * maxHeight
        else { continue }
        let key = Self.id(x, z)
        let old = columns[key] ?? Column()
        let valid = ~(old.open | old.blocked) & (UInt64.max >> (64 - levels))
        if valid == 0 { continue }
        var bits: UInt64 = 0
        var unknown = valid
        while unknown != 0 {
          let y = unknown.trailingZeroBitCount
          unknown &= unknown - 1
          let height = Double(y) * step
          let depth = d + dz.y * height
          guard depth > ez, depth + ez < reach else { continue }
          let offset = q + Point(0, height, 0)
          let seen = footprint.covered(offset) { i, minimum in
            Double(depths[i]) > minimum && view.metres[i] == 0
          }
          if seen {
            let bit: UInt64 = 1 << y
            bits |= bit
            if old.once & bit != 0,
              crossing.separated(from: origins[old.witness], at: centre + offset, by: 0.38)
            {
              columns[key, default: old].open |= bit
            }
          }
        }
        if bits != 0 {
          var fresh = columns[key] ?? old
          fresh.once = bits & ~fresh.open
          fresh.witness = origins.count - 1
          columns[key] = fresh
        }
      }
    }
  }
}

extension Volume: CoarseFlightSpace {
  func preservesClearance(
    from start: Point, to end: Point, halfExtents h: Point, provedBy t: Double
  ) -> Bool {
    guard t.isFinite, t >= 0, let grid = atlas, grid.time <= t, start.sane, end.sane, h.sane,
      h.min() >= 0, h.max() <= 10,
      (end - start).length <= 100, permitted(start, end, h)
    else { return false }
    // Sufficient continuous certificate for level transit. Find a common
    // limiting floor or roof across the whole prism. If every column
    // touches that same closed layer and the grown prism fits, distance
    // to closed space is constant. Testing endpoints alone would permit
    // an approach after passing a gap between two obstacles.
    guard start.y == end.y, grid.covers(start - h, start + h) else { return false }
    let a = Point(min(start.x, end.x), start.y, min(start.z, end.z))
    let b = Point(max(start.x, end.x), start.y, max(start.z, end.z))
    let cell = SurveyGrid.cell
    let x = SurveyGrid.bin(start.x)
    let z = SurveyGrid.bin(start.z)
    func open(_ x: Int, _ y: Int, _ z: Int) -> Bool {
      guard y >= 0, y < grid.levels, let c = grid.columns[SurveyGrid.id(x, z)] else { return false }
      return c.open & ~c.blocked & (1 << y) != 0
    }
    var top = SurveyGrid.bin(start.y - grid.base)
    var bottom = top
    while open(x, top, z) { top += 1 }
    while open(x, bottom, z) { bottom -= 1 }
    let floor = grid.base + Double(bottom + 1) * cell
    let roof = grid.base + Double(top) * cell
    let below = start.y - floor
    let above = roof - start.y
    let layer = below <= above ? bottom : top
    let r = min(below, above) - h.y
    guard r > 0, permitted(start, end, h + r), start.y + h.y + r <= min(limit, space.ceiling) else {
      return false
    }
    for u in SurveyGrid.bin(a.x)...SurveyGrid.bin(b.x) {
      for v in SurveyGrid.bin(a.z)...SurveyGrid.bin(b.z) where open(u, layer, v) { return false }
    }
    // The two bounding planes may touch closed cells. Inspect exactly
    // the intervening layers, also at negative and non-integral floors.
    let lo = max(bottom + 1, SurveyGrid.bin(start.y - h.y - r - grid.base))
    let hi = min(top - 1, SurveyGrid.bin(start.y + h.y + r - grid.base))
    guard evidence.intact(from: a - h - r, to: b + h + r) else { return false }
    return grid.covers(
      Point(a.x - h.x - r, grid.base + (Double(lo) + 0.5) * cell, a.z - h.z - r),
      Point(b.x + h.x + r, grid.base + (Double(hi) + 0.5) * cell, b.z + h.z + r))
  }
}
