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
    var cursor = 0
    while cursor < nodes.count && nodes.count < 6000 {
      let k = nodes[cursor]
      cursor += 1
      for delta in Key.neighbours {
        let next = k + delta
        if !seen.insert(next).inserted { continue }
        let p = point(next)
        guard p.y >= map.space.floor + 0.68, p.y <= map.space.ceiling - 0.53, map.fits(p, box)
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
  func best(survey: Survey, visited: [Point]) -> Viewpoint? {
    var best: Viewpoint?
    for (index, k) in nodes.enumerated() where index % max(1, nodes.count / 128) == 0 {
      let p = point(k)
      let distance = visited.reduce(10.0) { min($0, ($1 - p).length) }
      guard distance >= 1.05 else { continue }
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
              if !s.covered && (s.direction * ray).sum() < cos(15 * .pi / 180) { gain = 1.6 }
            } else {
              gain = 1
            }
            gain *= min(1, 3 / r)
            break
          }
          total += gain
          if gain > peak {
            peak = gain
            yaw = angle
            pitch = tilt
          }
        }
      }
      // Prefer a useful baseline, and penalize travel and hovering near boundaries.
      let cost = Double(costs[k] ?? 0) * Self.spacing
      // Favour mid-room stations. Reserve room for stopping, delayed
      // observations and wall push even when a narrower passage is traversable.
      let comfort =
        map.fits(p, box + Point(repeating: 0.20))
        ? 1.0
        : map.fits(p, box + Point(repeating: 0.10)) ? 0.73 : 0.24
      let score = total * min(2.2, distance) * comfort / (1 + 0.055 * cost)
      if score > (best?.score ?? 0) {
        best = .init(position: p, yaw: yaw, pitch: pitch, score: score)
      }
    }
    return best
  }
}
