import DroneKit
@testable import DroneSimulated
import Foundation

// Optimistic, finite candidate set. The greedy pass runs the real horizontal
// scorer on empty copies, never on the flight's accumulating measurements.
final class Tour {
  struct Stop {
    let p: P
    let yaw, pitch: Double
    var image = true
    var camera: Pose { SimulatedWorld.pose(at: p, yaw: yaw, pitch: pitch) }
  }
  struct View {
    let stop: Stop
    let rays: [(Int, P, Bool)]
  }

  let world: SimulatedWorld
  let home: P
  let nodes: [P]
  let views: [Stop]
  private(set) var index = 0
  private(set) var returning = false
  private(set) var end = "tour complete"
  private var path = [P]()
  private var hold: Double?
  private var previous: P = .zero

  init(_ world: SimulatedWorld, mission: Mission, plan: Footprint) {
    self.world = world
    home = world.launch.position + P(0, 1.2, 0)
    nodes = RoomCoverage.flood(world, permission: mission)
    let safe = nodes.filter { p in
      let h = SimulatedWorld.profile.halfExtents + 0.18
      return p.y > h.y && !world.boxes.dropFirst().contains {
        $0.intersects(from: p, to: p, halfExtents: h)
      }
    }
    views = Self.cover(safe, home: home, world: world, plan: plan)
  }

  static func cover(_ points: [P], home: P, world: SimulatedWorld, plan: Footprint) -> [Stop] {
    var ids = [P: Int]()
    for cells in plan.buckets.values {
      for c in cells { ids[c.p] = ids.count }
    }
    var candidates = [View]()
    for p in points {
      let k = SIMD3<Int>(((p - home) / 0.4).rounded(.toNearestOrAwayFromZero))
      guard (k.y == 2 || k.y == 0), k.x % 2 == 0, k.z % 2 == 0 else { continue }
      for i in 0..<6 {
        let stop = Stop(p: p, yaw: Double(i % 4) * .pi / 2, pitch: i < 4 ? -0.91 : -1.47)
        var trial = plan
        trial.observe(Exposure(time: 0, body: stop.camera, camera: stop.camera, velocity: .zero, world: world))
        var rays = [(Int, P, Bool)]()
        for cells in trial.buckets.values {
          for cell in cells {
            if let ray = cell.coarse { rays.append((ids[cell.p]!, ray, cell.close != nil)) }
          }
        }
        if !rays.isEmpty { candidates.append(View(stop: stop, rays: rays)) }
      }
    }
    let cosine = cos(15 * Double.pi / 180)
    var first = [P?](repeating: nil, count: plan.total)
    var paired = Set<Int>()
    var selected = [Stop]()
    while !candidates.isEmpty {
      var best = 0, choice = 0
      for (i, candidate) in candidates.enumerated() {
        var gain = 0
        for (j, ray, fine) in candidate.rays where !paired.contains(j) {
          if let other = first[j] {
            if (other * ray).sum() <= cosine { gain += fine ? 6 : 5 }
          } else { gain += fine ? 2 : 1 }
        }
        if gain > best { best = gain; choice = i }
      }
      if best == 0 { break }
      let view = candidates.remove(at: choice)
      selected.append(view.stop)
      for (i, ray, _) in view.rays {
        if let other = first[i] {
          if (other * ray).sum() <= cosine { paired.insert(i) }
        } else { first[i] = ray }
      }
    }
    return order(selected, from: home)
  }

  // Nearest neighbour followed by 2-opt, with time for yaw in the edge cost.
  static func order(_ selected: [Stop], from home: P) -> [Stop] {
    func cost(_ a: Stop, _ b: Stop) -> Double {
      max((a.p - b.p).norm / 0.8, abs(atan2(sin(a.yaw-b.yaw), cos(a.yaw-b.yaw))))
    }
    var left = selected
    let start = Stop(p: home, yaw: 0, pitch: 0, image: false)
    var route = [start]
    while !left.isEmpty {
      let current = route.last!
      let i = left.indices.min { cost(current, left[$0]) < cost(current, left[$1]) }!
      route.append(left.remove(at: i))
    }
    route.append(start)
    for _ in 0..<8 {
      var changed = false
      for i in 1..<(route.count - 1) {
        for j in (i + 1)..<(route.count - 1) {
          let a = route[i-1], b = route[i], c = route[j], d = route[j+1]
          if cost(a,c) + cost(b,d) + 1e-6 < cost(a,b) + cost(c,d) {
            route[i...j].reverse()
            changed = true
          }
        }
      }
      if !changed { break }
    }
    return Array(route.dropFirst().dropLast())
  }

  // Find a bypass in the reachable 40 cm lattice, then shortcut only
  // segments with swept clearance. Carry extra room for tracking a corner.
  func route(_ a: P, _ b: P) -> [P]? {
    for extra in [0.15, 0.08] {
      let half = SimulatedWorld.profile.halfExtents + extra
      func clear(_ x: P, _ y: P) -> Bool {
        !world.boxes.contains { $0.intersects(from: x, to: y, halfExtents: half) }
      }
      if clear(a,b) { return [b] }
      func key(_ p: P) -> SIMD3<Int> { SIMD3<Int>(((p - home) / 0.4).rounded(.toNearestOrAwayFromZero)) }
      let grid = Dictionary(uniqueKeysWithValues: nodes.map { (key($0), $0) })
      var pred = [P: P]()
      var queue = nodes.filter { ($0 - a).norm < 0.8 && clear(a,$0) }
      for p in queue { pred[p] = a }
      var i = 0
      while i < queue.count {
        let p = queue[i]
        i += 1
        if clear(p,b) {
          var reversed = [b, p]
          var q = p
          while let parent = pred[q], parent != a {
            if clear(parent, reversed[reversed.count - 2]) { reversed.removeLast() }
            reversed.append(parent)
            q = parent
          }
          return reversed.reversed()
        }
        for axis in 0...2 {
          for step in [-1, 1] {
            var k = key(p)
            k[axis] += step
            if let next = grid[k], pred[next] == nil, clear(p,next) {
              queue.append(next)
              pred[next] = p
            }
          }
        }
      }
    }
    return nil
  }

  func wish(_ e: Exposure, remaining: Double) -> FlightWish {
    let p = e.body.position
    if !returning && (index == views.count || remaining <= 35 + 3 * (p - home).norm) {
      returning = true
      if index != views.count { end = "battery return" }
      path.removeAll()
    }
    let target = returning ? Stop(p: home, yaw: 0, pitch: -1.4, image: false) : views[index]
    if path.isEmpty {
      guard let track = route(p, target.p) else {
        if returning { end = "no return path"; return FlightWish(phase: .land) }
        index += 1
        return FlightWish(phase: .hover)
      }
      path = track
    }
    while path.count > 1 && (path[0] - p).norm < 0.065 { path.removeFirst() }
    let delta = path[0] - p
    let angle = target.yaw - e.body.headingInMap
    let yaw = atan2(sin(angle), cos(angle))
    let pitch = asin(max(-1, min(1, e.camera.worldRate([0,0,-1]).y)))
    if path.count == 1 && delta.norm < 0.065 && e.velocity.norm < 0.08 {
      if returning { return FlightWish(phase: .land) }
      if abs(yaw) < 0.045 && abs(pitch - target.pitch) < 0.03 {
        hold = hold ?? e.time
        if e.time - hold! >= 0.30 {
          index += 1
          hold = nil
          path.removeAll()
        }
      } else { hold = nil }
    } else { hold = nil }
    let desired = delta * min(1.7, 0.8 / max(0.001, delta.norm))
    let change = desired - previous
    previous += change * min(1, 1.2 * 0.05 / max(0.001, change.norm))
    return FlightWish(phase: returning ? .goHome : .explore, velocity: previous,
      turn: max(-1, min(1, 2.25 * yaw)), gimbalPitch: target.pitch)
  }
}
