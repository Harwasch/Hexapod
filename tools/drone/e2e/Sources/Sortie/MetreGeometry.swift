import DroneKit
import Foundation

@testable import DroneSimulated

/// Independent, offline geometry. No guard inputs or map edits. All contacts,
/// including exact grazes, go through the simulator's own swept-box test.
enum Fixtures {
  static func world(_ name: String) throws -> SimulatedWorld? {
    let pieces = name.split(separator: "-", omittingEmptySubsequences: false)
    guard pieces.first == "room" || pieces.first == "door" else { return nil }
    guard pieces.count == 2, let cm = Int(pieces[1]), (40...400).contains(cm) else {
      throw DroneFailure.refused("Fixture width")
    }
    let half = Double(cm) / 200
    var world = SimulatedWorld(home: 1, seed: 2)
    if pieces[0] == "door" {
      guard cm <= 146, let z = world.doorway?.z else { throw DroneFailure.refused("Aperture") }
      if cm < 146 {
        // Fill only the newly closed strips. Overlapping the partition
        // would count the same wall twice in the area denominator.
        world.boxes += [
          SimBox(P(-0.73, 0, z - 0.12), P(-half, 2.24, z), .plaster, 0xe9dfce),
          SimBox(P(half, 0, z - 0.12), P(0.73, 2.24, z), .plaster, 0xe9dfce),
        ]
      }
    } else {
      world.boxes = Array(world.boxes.prefix(2)) + walls(half)
    }
    return world
  }

  static func jambs(_ w: Double, z: Double = 0) -> [SimBox] {
    [
      SimBox(P(-6, 0, z - 0.12), P(-w, 3, z), .plaster, 0xe9dfce),
      SimBox(P(w, 0, z - 0.12), P(6, 3, z), .plaster, 0xe9dfce),
      SimBox(P(-w, 2.24, z - 0.12), P(w, 3, z), .plaster, 0xe9dfce),
    ]
  }
  static func walls(_ w: Double) -> [SimBox] {
    [
      SimBox(P(-w - 0.1, 0, -w), P(-w, 3, w), .plaster, 0xe9dfce),
      SimBox(P(w, 0, -w), P(w + 0.1, 3, w), .plaster, 0xc05e38),
      SimBox(P(-w, 0, -w - 0.1), P(w, 3, -w), .oak, 0xc89469),
      SimBox(P(-w, 0, w), P(w, 3, w + 0.1), .plaster, 0x327775),
    ]
  }

  struct Check: Codable {
    let half: P
    let move: Double
    let name: String
  }

  // Centreline through a 12 cm wall. In the room put the segment symmetrically
  // around the centre. Headroom is checked separately from the width search.
  static func fits(_ test: Check, cm: Int, door: Bool) -> Bool {
    let h = test.half
    guard (1...1000).contains(cm), h.indices.allSatisfy({ h[$0] > 0 && h[$0] < 5 }),
      (0...4).contains(test.move)
    else { return false }
    let w = Double(cm) / 200
    let y = door ? 1.12 : 1.35
    let d = door ? h.z + 0.25 : test.move / 2
    let obstacles = door ? jambs(w) : walls(w)
    return h.y < y
      && !obstacles.contains { $0.intersects(from: P(0, y, d), to: P(0, y, -d), halfExtents: h) }
  }
  static func threshold(_ test: Check, door: Bool) -> Int? {
    guard fits(test, cm: 1000, door: door) else { return nil }
    var lo = 0
    var hi = 1000
    while hi - lo > 1 {
      let mid = (hi + lo) / 2
      if fits(test, cm: mid, door: door) { hi = mid } else { lo = mid }
    }
    return hi
  }
  /// Test the six inner faces of a bare 2.7 m high square room. The
  /// collision-free component is convex. Check witnesses including corners
  /// and intermediate stations on a 5 x 5 x 5 grid, inset by 1 mm.
  static func roomScore(_ test: Check, cm: Int) -> Double {
    guard fits(test, cm: cm, door: false) else { return 0 }
    let w = Double(cm) / 200
    let limit = P(w, 1.35, w)
    let free = limit - test.half - 0.001
    guard free.min() > 0 else { return 0 }
    let centre = P(0, 1.35, 0)
    let sides = walls(w)
    var nodes = [P]()
    let sampling = [-1.0, 1, 0, -0.5, 0.5]
    for x in sampling {
      for y in sampling {
        for z in sampling {
          let p = centre + P(x, y, z) * free
          if !sides.contains(where: { $0.intersects(from: p, to: p, halfExtents: test.half) }) {
            nodes.append(p)
          }
        }
      }
    }
    var seen = 0.0
    var total = 0.0
    let cosine = cos(15 * Double.pi / 180)
    func pair(_ patch: Surface.Patch) -> Bool {
      var rays = [P]()
      for p in nodes {
        guard let ray = patch.visible(p, []) else { continue }
        if rays.contains(where: { ($0 * ray).sum() <= cosine }) { return true }
        rays.append(ray)
      }
      return false
    }
    for axis in 0..<3 {
      let a = (axis + 1) % 3
      let b = (axis + 2) % 3
      let m = Int(ceil(10 * limit[a]))
      let n = Int(ceil(10 * limit[b]))
      let area = 4 * limit[a] * limit[b] / Double(m * n)
      for sign in [-1.0, 1.0] {
        var normal = P.zero
        normal[axis] = -sign
        var q = centre
        q[axis] += sign * limit[axis]
        for j in 0..<m {
          q[a] = centre[a] + limit[a] * ((2 * Double(j) + 1) / Double(m) - 1)
          for k in 0..<n {
            q[b] = centre[b] + limit[b] * ((2 * Double(k) + 1) / Double(n) - 1)
            if pair(.init(centre: q, normal: normal, area: area)) { seen += area }
            total += area
          }
        }
      }
    }
    return seen / total
  }

  static func check(_ path: String) throws {
    let tests = try JSONDecoder().decode(
      [Check].self, from: Data(contentsOf: URL(fileURLWithPath: path)))
    for test in tests {
      for door in [true, false] {
        let cm = threshold(test, door: door)
        if let cm {
          guard fits(test, cm: cm, door: door), !fits(test, cm: cm - 1, door: door) else {
            throw DroneFailure.refused("Unbracketed width")
          }
        }
        print(test.name, door ? "door" : "room", cm ?? -1)
        if !door, let cm {
          var match = false
          for width in cm...max(cm, 500) {
            let denominator = roomScore(test, cm: width)
            if denominator >= 0.90 {
              print(test.name, "room90", width)
              match = true
              break
            }
          }
          if !match { print(test.name, "room90", -1) }
        }
      }
    }
  }
}

/// Two independent rays to a fixed set of patches. Larger boxes can only
/// remove witnesses. No change to the denominator during the search.
struct MetreGeometry {
  let world: SimulatedWorld
  let boxes: [SimBox]
  let low, high, origin: P
  let step: Double
  let patches: [Surface.Patch]

  init(_ world: SimulatedWorld, step: Double) throws {
    guard [0.1, 0.2, 0.4].contains(step), world.home == 1 || world.home == 8 else {
      throw DroneFailure.unsupported
    }
    self.world = world
    self.step = step
    let corners = world.space.outline
    let lo = world.home == 1 ? P(corners[0].x, 0, corners[0].y) : P(-1, 0, -13)
    let hi = world.home == 1 ? P(corners[2].x, world.space.ceiling, corners[2].y) : P(9, 6, -1)
    low = lo
    high = hi
    origin = world.launch.position + P(0, 1.2, 0)
    let objects = world.boxes.filter { ($0.high - lo).min() >= 0 && (hi - $0.low).min() >= 0 }
    boxes = objects
    var all = [Surface.Patch]()
    for (index, box) in objects.enumerated() {
      for i in 0..<3 {
        let a = (i + 1) % 3
        let b = (i + 2) % 3
        for sign in [-1.0, 1.0] {
          var p = box.low
          if sign > 0 { p[i] = box.high[i] }
          if p[i] < lo[i] || p[i] > hi[i] || (index == 0 && !(sign > 0 && i == 1)) { continue }
          let x = max(lo[a], box.low[a])
          let y = max(lo[b], box.low[b])
          let dx = min(hi[a], box.high[a]) - x
          let dy = min(hi[b], box.high[b]) - y
          if dx <= 0 || dy <= 0 { continue }
          let m = Int(ceil(dx / 0.2))
          let n = Int(ceil(dy / 0.2))
          var normal = P.zero
          normal[i] = sign
          for j in 0..<m {
            p[a] = x + (Double(j) + 0.5) * dx / Double(m)
            for k in 0..<n {
              p[b] = y + (Double(k) + 0.5) * dy / Double(n)
              let q = p + normal * 0.00001
              if objects.contains(where: { $0.intersects(from: q, to: q) }) { continue }
              all.append(.init(centre: p, normal: normal, area: dx * dy / Double(m * n)))
            }
          }
        }
      }
    }
    patches = all
  }

  static func half(_ r: Double) -> P {
    let h = SimulatedWorld.profile.halfExtents
    return P(r, r - hypot(h.x, h.z) + h.y, r)
  }

  func poses(_ r: Double) -> [P] {
    let h = Self.half(r)
    let obstacles = boxes.dropFirst()
    let minP = low + h
    let maxP = high - h
    let nx = Int((high.x - low.x) / step) + 3
    let ny = Int((high.y - low.y) / step) + 3
    let nz = Int((high.z - low.z) / step) + 3
    let centre = SIMD3<Int>(((origin - low) / step).rounded(.down)) &+ SIMD3(repeating: 1)
    func point(_ i: Int) -> P {
      let k = SIMD3(i % nx, (i / nx) % ny, i / (nx * ny))
      return origin + P(k &- centre) * step
    }
    var seen = [Bool](repeating: false, count: nx * ny * nz)
    var queue = [Int]()
    // Seed only nodes reached by a clear vertical shaft above this pad.
    for y in 1..<ny - 1 {
      let i = (centre.z * ny + y) * nx + centre.x
      let p = point(i)
      if (p - minP).min() <= 0 || (maxP - p).min() <= 0 { continue }
      if obstacles.contains(where: {
        $0.intersects(from: world.launch.position, to: p, halfExtents: h)
      }) {
        continue
      }
      queue.append(i)
      seen[i] = true
    }
    let offsets = [1, -1, nx, -nx, nx * ny, -nx * ny]
    var index = 0
    while index < queue.count {
      let i = queue[index]
      let start = point(i)
      index += 1
      for delta in offsets {
        let j = i + delta
        guard seen.indices.contains(j), !seen[j] else { continue }
        let p = point(j)
        guard (p - minP).min() > 0, (maxP - p).min() > 0 else { continue }
        guard !obstacles.contains(where: { $0.intersects(from: start, to: p, halfExtents: h) })
        else { continue }
        seen[j] = true
        queue.append(j)
      }
    }
    return queue.map(point)
  }

  func visible(_ radius: Double, subset: [Surface.Patch]) -> [Surface.Patch] {
    let nodes = poses(radius)
    if nodes.isEmpty { return [] }
    var bins = [SIMD3<Int>: [P]]()
    func bucket(_ p: P) -> SIMD3<Int> { SIMD3<Int>(p.rounded(.down)) }
    for p in nodes { bins[bucket(p), default: []].append(p) }
    let keys = Array(bins.keys)
    let cosine = cos(15 * Double.pi / 180)
    return subset.filter { patch in
      let p = patch.centre
      let nearby = boxes.filter { $0.distance(from: p) <= 5 }
      var rays = [P]()
      func witnesses(_ candidates: [P]) -> Bool {
        for node in candidates {
          guard let ray = patch.visible(node, nearby) else { continue }
          if rays.contains(where: { ($0 * ray).sum() <= cosine }) { return true }
          rays.append(ray)
        }
        return false
      }
      let first = bucket(p + patch.normal * (radius + 0.55))
      if let bin = bins[first], witnesses(bin) { return true }
      for key in keys where key != first {
        let d = P(key) + 0.5 - p
        if (d * patch.normal).sum() <= -0.5 || d.norm > 5.87 { continue }
        if witnesses(bins[key]!) { return true }
      }
      return false
    }
  }
  func run() throws {
    let h = SimulatedWorld.profile.halfExtents
    let minRadius = hypot(h.x, h.z) + 0.08
    let denominator = visible(minRadius, subset: patches)
    let area = denominator.reduce(0) { $0 + $1.area }
    guard area > 0 else { throw DroneFailure.refused("Empty surface") }
    var cache = [Int: Double]()
    func score(_ cm: Int) -> Double {
      if let known = cache[cm] { return known }
      let value = visible(Double(cm) / 100, subset: denominator).reduce(0) { $0 + $1.area } / area
      cache[cm] = value
      return value
    }
    var lo = Int(ceil(100 * minRadius))
    var hi = 400
    guard score(lo) >= 0.9, score(hi) < 0.9 else { throw DroneFailure.refused("Unbracketed score") }
    while hi - lo > 1 {
      let mid = (lo + hi) / 2
      if score(mid) >= 0.9 { lo = mid } else { hi = mid }
    }
    // Coverage alone can include views through an opening that blocks
    // passage. Independently require a centre on the far side.
    var passage = lo
    if let door = world.doorway {
      func passes(_ cm: Int) -> Bool {
        poses(Double(cm) / 100).contains { $0.z < door.z - 1 }
      }
      var upper = hi
      passage = 0
      while upper - passage > 1 {
        let mid = (passage + upper) / 2
        if passes(mid) { passage = mid } else { upper = mid }
      }
      guard passage > 0, score(passage) >= 0.9 else {
        throw DroneFailure.refused("No door passage")
      }
    }
    print(
      step, area, denominator.count, lo, score(lo), hi, score(hi), score(39), score(40),
      passage, score(passage))
  }
}
