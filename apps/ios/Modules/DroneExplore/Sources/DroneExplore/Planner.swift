import DroneKit
import Foundation

struct Viewpoint: Sendable {
  var position: Point
  var yaw, pitch, score: Double
}

/// Uniform-cost search on a 32 cm lattice. One expansion supplies exact shortest
/// distances to *all* candidate stations, including the route back to launch.
/// Nodes and edges both require clearance. Only shorten a route after a sweep.
struct Routes {
  let map: Volume
  let box: Point
  let start: Point
  let anchor: Point
  var nodes: [Key] = []
  var parents: [Key: Key] = [:]
  var costs: [Key: Int] = [:]
  static let spacing = Key.size * 2

  init(map: Volume, box: Point, from start: Point, home: Point) {
    self.map = map
    self.box = box
    self.start = start
    anchor = home
    guard map.fits(start, box, checkBelow: false) else { return }
    let offset = ((start - home) / Self.spacing).rounded(.toNearestOrAwayFromZero)
    let first = Key(Int32(offset.x), Int32(offset.y), Int32(offset.z))
    var seen = Set<Key>()
    for k in [first] + Key.neighbours.map({ first + $0 }) {
      if map.clear(start, point(k), box) {
        nodes.append(k)
        costs[k] = 0
        seen.insert(k)
        break
      }
    }
    var index = StationIndex(map)
    var cursor = 0
    while cursor < nodes.count && nodes.count < 6000 {
      let k = nodes[cursor]
      cursor += 1
      for delta in Key.neighbours {
        let next = k + delta
        if !seen.insert(next).inserted { continue }
        let p = point(next)
        guard p.y >= map.space.floor + 0.68, p.y <= map.space.ceiling - 0.53, index.fits(p, box)
        else { continue }
        // Adjacent boxes overlap on the sole changing axis, so their
        // union is the whole swept box.
        guard box.min() >= Self.spacing / 2 || map.clear(point(k), p, box) else { continue }
        nodes.append(next)
        costs[next] = (costs[k] ?? 0) + 1
        parents[next] = k
      }
    }
  }

  func point(_ k: Key) -> Point {
    anchor + Point(Double(k.x), Double(k.y), Double(k.z)) * Self.spacing
  }

  func path(to target: Point) -> [Point] {
    if map.clear(start, target, box) { return [target] }
    guard var k = nodes.first(where: { (point($0) - target).length < 0.001 }) else { return [] }
    var reverse = [point(k)]
    while let prev = parents[k] {
      reverse.append(point(prev))
      k = prev
    }
    var path = [Point]()
    var current = start
    while !reverse.isEmpty {
      guard let j = reverse.firstIndex(where: { map.clear(current, $0, box) }) else { return [] }
      current = reverse[j]
      path.append(current)
      reverse.removeSubrange(j...)
    }
    return path
  }

  /// Score a stratified set of reachable poses by ray marching into the map.
  /// Unknown next to free is a frontier, never a translation target. Existing
  /// surfaces earn gain only for a fresh angle at a usable distance.
  func best(
    survey: Survey, visited: [Point], returnPath: [Point], seconds: Double = .infinity,
    infill: Bool = false, lens: Lens? = nil, currentBound: Double = 0,
    deferred: DeferredDoors = DeferredDoors(), now: Double = 0, excluding: [Point] = [],
    canStart: (Point) -> Bool = { _ in true }
  )
    -> Viewpoint?
  {
    // First rank reachable neighbourhoods. Charge the checked path both
    // ways before spending time on yaw and gimbal search.
    var areas = [Key: Double]()
    let mission = map.mission
    let detail = mission?.detail ?? .standard
    let scale = detail == .fine ? 0.72 : detail == .overview ? 1.4 : 1
    for (i, k) in nodes.enumerated() where i % max(1, nodes.count / 512) == 0 {
      let p = point(k)
      guard excluding.allSatisfy({ ($0 - p).length > Self.spacing }) else { continue }
      let cost = Double(costs[k] ?? 0) * Self.spacing / 0.22
      guard 2 * cost + 50 <= seconds else { continue }
      let area = Key(p).tile
      let texture = survey.texture[area] ?? 0.6
      let baseline = visited.reduce(4.0) { min($0, ($1 - p).length) }
      var priority = 1.0
      if let mission {
        priority = 0.1
        for a in mission.scan {
          let rank = mission.order.firstIndex(of: a.id) ?? mission.order.count
          let weight = 1 / Double(1 + rank)
          if a.includes(p) {
            priority = max(priority, weight)
          } else {
            let distance = a.outline.reduce(10000.0) {
              min($0, (($1 - p.flat) * ($1 - p.flat)).sum())
            }
            priority = max(priority, weight / (1 + sqrt(distance)))
          }
        }
      }
      let gain = priority * baseline * (0.5 + texture) / (35 + cost)
      areas[area] = max(areas[area] ?? 0, gain)
    }
    let shortlist = Set(
      areas.keys.sorted {
        areas[$0] == areas[$1] ? $0 < $1 : areas[$0]! > areas[$1]!
      }.prefix(8))
    var checkpoints = [Point]()
    var a = start
    for b in returnPath {
      let steps = max(1, Int(ceil((b - a).length / Key.size)))
      for i in 0..<steps { checkpoints.append(a + (b - a) * (Double(i) / Double(steps))) }
      a = b
    }
    var best: Viewpoint?
    var bestRoom = 0.0
    for (index, k) in nodes.enumerated()
    where index % max(1, nodes.count / (infill || survey.coverage > 0.90 ? 512 : 128)) == 0 {
      let p = point(k)
      guard excluding.allSatisfy({ ($0 - p).length > Self.spacing }) else { continue }
      let distance = visited.reduce(10.0) { min($0, ($1 - p).length) }
      // Keep downward range precision high enough to distinguish the
      // support layer from a low obstacle. Budget three sigma of scatter
      // plus the two-sigma exclusion band that must stay closed.
      guard map.stationError(at: p, currentBound: currentBound) <= 2 * Key.size else { continue }
      guard !deferred.blocks(from: start, to: p, at: now), shortlist.contains(Key(p).tile) else {
        continue
      }
      // Where a full station baseline does not fit, require explicit
      // parallax on a measured, unfinished surface in the view search.
      var measuredParallax = false
      guard checkpoints.allSatisfy({ map.canSeePassage(from: p, through: $0, home: anchor) }) else {
        continue
      }
      var ancestor = parents[k]
      var safe = true
      while let node = ancestor {
        let q = point(node)
        guard map.canSeePassage(from: p, through: q, home: anchor),
          map.canSeePassage(from: p, through: (q + point(parents[node] ?? node)) / 2, home: anchor)
        else {
          safe = false
          break
        }
        ancestor = parents[node]
      }
      guard safe else { continue }
      var total = 0.0
      var peak = 0.0
      var yaw = 0.0
      var pitch = 0.0
      for tilt in [0.0, -0.48, 0.48, -1.05, 1.05] {
        for sector in 0..<12 {
          let angle = Double(sector) * Double.pi / 6
          let ray = Point(sin(angle) * cos(tilt), sin(tilt), -cos(angle) * cos(tilt))
          var gain = 0.0
          for i in 2...30 {
            let r = Double(i) * Key.size
            let key = Key(p + ray * r)
            let state = map.state(key)
            if state == .free { continue }
            if state == .unknown {
              if map.allowed[key.column] != false && abs(tilt) < 0.6 { gain = 2 }
            } else if let s = survey.sightings[key] {
              if !s.covered && (s.direction * ray).sum() < cos(15 * .pi / 180) {
                gain = 1.6
                if map.scans(key.centre) { measuredParallax = true }
              }
            } else {
              gain = 1
            }
            // Contiguous solid neighbours provide a lower bound on size.
            if state == .solid {
              if !map.scans(key.centre) { gain = 0 }
              let extent = Key.neighbours.filter { map.state(key + $0) == .solid }.count
              let standoff = (1.2 + 0.48 * Double(extent)) * scale
              gain *= min(1, standoff / r, 2 * r / standoff)
              if tilt < -0.5 { gain *= 1.25 }
            }
            gain *= min(1, 3 / r)
            break
          }
          if let lens, gain > 0 {
            let support = survey.landmarks.visible(from: p, yaw: angle, pitch: tilt, lens: lens)
            gain *= 0.5 + support.score
          }
          total += gain
          if gain > peak {
            peak = gain
            yaw = angle
            pitch = tilt
          }
        }
      }
      guard
        distance >= 1.05 * scale
          || (measuredParallax && distance >= Self.spacing * (infill ? 1 : 2))
      else {
        continue
      }
      // Prefer a useful baseline, and penalize travel and hovering near boundaries.
      let cost = Double(costs[k] ?? 0) * Self.spacing
      // Favour mid-room stations. Reserve room for stopping, delayed
      // observations and wall push even when a narrower passage is traversable.
      let comfort =
        map.fits(p, box + Point(repeating: 0.20))
        ? 1.0
        : map.fits(p, box + Point(repeating: 0.10)) ? 0.73 : 0.24
      let area = Key(p).tile
      // Obtain a second angle in a newly entered alcove before
      // spending the return leg crossing a narrow gap again.
      let nearby = visited.filter { ($0 - p).length < 3.1 }
      let paired = nearby.count == 1 && (start - p).length < 3.1 ? 2.5 : 1.0
      let high = min(1.55, max(1, (p.y - map.padHeight) / 1.8))
      let score =
        total * paired * high * min(2.2, distance) * comfort * sqrt(areas[area] ?? 0)
        / (1 + 0.055 * cost)
      guard score > 0, score >= (best?.score ?? 0), canStart(p) else { continue }
      let room = map.spareRoom(at: p, box: box)
      if score > (best?.score ?? 0) || room > bestRoom {
        bestRoom = room
        best = .init(position: p, yaw: yaw, pitch: pitch, score: score)
      }
    }
    return best
  }
}

/// Per-search cache for the overlapping station footprints. One bit per
/// height means this exact voxel is open with no obstacle below it. Outside
/// the cached slab fall back to the full check. Every accepted route still
/// requires a complete sweep in the live map.
struct StationIndex {
  private let map: Volume
  private let base: Int32
  private let count: Int32
  private var columns = [Key: UInt64]()

  init(_ map: Volume) {
    self.map = map
    base = Key(Point(0, map.space.floor, 0)).y
    count = min(
      64, Key(Point(0, min(map.space.ceiling, max(map.limit, map.space.floor)), 0)).y - base + 1)
  }

  private mutating func clear(_ k: Key) -> UInt64 {
    if let value = columns[k] { return value }
    var result: UInt64 = 0
    if map.allowed[k] == true && !map.lintels.contains(k) {
      let start = map.obstacleStart(k, bottom: base + 2)
      for i in 0..<count {
        let value = map.evidence[Key(k.x, base + i, k.z)]
        if value < 0 && base + i >= start { break }
        if value == 1 { result |= 1 << i }
      }
    }
    columns[k] = result
    return result
  }

  mutating func fits(_ p: Point, _ h: Point) -> Bool {
    let lo = Key(p - h)
    let hi = Key(p + h)
    guard lo.y >= base, hi.y < base + count else { return map.fits(p, h) }
    guard p.y - h.y > map.space.floor, p.y + h.y < min(map.limit, map.space.ceiling),
      map.permitted(p, p, h)
    else { return false }
    let mask = (UInt64.max << (lo.y - base)) & (UInt64.max >> (63 - (hi.y - base)))
    for x in lo.x...hi.x {
      for z in lo.z...hi.z where clear(Key(x, 0, z)) & mask != mask { return false }
    }
    return true
  }
}

extension Volume {
  /// A wall viewed obliquely from the next room can put its depth
  /// uncertainty across our only exit. With solids on both sides of a
  /// narrow passage, keep the projected four-sigma spread within one
  /// cell until we have come back through. This only vetoes new views.
  func canSeePassage(from p: Point, through q: Point, home: Point) -> Bool {
    for axis in [0, 2] {
      let other = 2 - axis
      let offset = abs(p[axis] - q[axis])
      guard (home[other] - q[other]) * (p[other] - q[other]) < 0, offset > 0,
        4 * (precision[Key(q).column]?.relative ?? .infinity) * offset > Key.size
      else { continue }
      func wall(_ sign: Double) -> Bool {
        for n in 2...7 {
          var r = q
          r[axis] += sign * Double(n) * Key.size
          if state(Key(r)) == .solid { return true }
        }
        return false
      }
      if wall(-1) && wall(1) { return false }
    }
    return true
  }
}
