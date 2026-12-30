import DroneKit
import Foundation

/// Immutable-by-value snapshots let the independent guard query the same map as planning.
struct Volume: FreeSpace {
  enum State { case unknown, free, solid }
  let space: ScanSpace
  let launch: Point
  // Negative = solid. Three distinct observations through it to re-open.
  var evidence: [Key: Int8] = [:]
  var floorReturns: Set<Key> = []
  var pad: Set<Key> = []
  var padObstacle: Set<Key> = []
  var lintels: Set<Key> = []
  var allowed: [Key: Bool] = [:]
  var exhausted = false
  var ground = true

  func state(_ key: Key) -> State {
    guard let n = evidence[key] else { return .unknown }
    return n > 0 ? .free : .solid
  }

  mutating func mark(_ key: Key, solid: Bool) {
    if evidence.count >= 350_000 {
      exhausted = true
      return
    }
    let p = key.centre
    if solid {
      evidence[key] = -3
    } else {
      if allowed[key.column] == nil {
        allowed[key.column] = space.allows(p.flat, margin: Key.size / sqrt(2))
      }
      if let n = evidence[key], n < -1 { evidence[key] = n + 1 } else { evidence[key] = 1 }
    }
  }

  // A lintel needs a measured surface below the ceiling. Projecting the
  // uncertainty band itself downwards would seal the floor under noisy ceilings.
  mutating func overhead(_ p: Point, uncertainty: Double) {
    if !space.throughDoorways && p.y > space.floor + 1.8 && p.y < space.ceiling - 0.18 - uncertainty
    {
      lintels.insert(Key(p).column)
    }
  }

  mutating func mesh(_ scan: SpinScan) throws {
    guard scan.vertices.count <= 2_000_000, scan.triangles.count <= 6_000_000,
      scan.triangles.count.isMultiple(of: 3)
    else { throw DroneFailure.refused("Mesh size") }
    for vertex in scan.vertices {
      let p = Point(vertex)
      guard p.sane else { throw DroneFailure.refused("Vertex") }
      if p.y > space.floor + 0.04 && p.y < space.floor + Key.size + 0.04 {
        padObstacle.insert(Key(p).column)
      }
      overhead(p, uncertainty: 0)
      mark(Key(p), solid: true)
    }
    var budget = 6_000_000
    for i in stride(from: 0, to: scan.triangles.count, by: 3) {
      let t = scan.triangles[i...i + 2]
      guard t.allSatisfy({ $0 < scan.vertices.count }) else {
        throw DroneFailure.refused("Triangle")
      }
      let a = Point(scan.vertices[Int(t[i])])
      let b = Point(scan.vertices[Int(t[i + 1])]) - a
      let c = Point(scan.vertices[Int(t[i + 2])]) - a
      let n = Int(ceil(max(b.length, c.length, (b - c).length) / (Key.size / 2)))
      guard n <= 1024 else { throw DroneFailure.refused("Long triangle") }
      budget -= n * n
      if budget < 0 { throw DroneFailure.refused("Mesh budget") }
      if n <= 1 { continue }
      for j in 0...n {
        for k in 0...(n - j) {
          mark(Key(a + (b * Double(j) + c * Double(k)) / Double(n)), solid: true)
        }
      }
    }
  }

  /// The floor is a support surface only for a supervised vertical lift at the
  /// measured pad. A pad column needs a range return at floor height and free
  /// evidence all the way up. Never waive an obstacle in the same column.
  private func open(_ key: Key, lifting: Bool) -> Bool {
    guard allowed[key.column] == true, !lintels.contains(key.column) else { return false }
    if lifting && key.y <= Key(Point(0, space.floor + 0.04, 0)).y {
      return pad.contains(key.column) && !padObstacle.contains(key.column)
    }
    return evidence[key] == 1
  }

  /// Require recent or spin evidence of a level floor in every touchdown
  /// column, and an empty shaft above the surface uncertainty layer.
  func canLand(_ p: Point, _ box: Point) -> Bool {
    guard fits(p, box) else { return false }
    let low = Key(p - box)
    let high = Key(p + box)
    let bottom = Key(Point(0, space.floor + Key.size + 0.04, 0)).y
    guard bottom <= high.y else { return false }
    for x in low.x...high.x {
      for z in low.z...high.z {
        let column = Key(x, 0, z)
        guard floorReturns.contains(column), !padObstacle.contains(column) else { return false }
        for y in bottom...high.y where !open(Key(x, y, z), lifting: false) { return false }
      }
    }
    return true
  }

  // A forced LAND can interrupt any segment. Also avoid flying directly
  // above furniture or steps even when there is clearance at cruise height.
  private func hazardBelow(_ lo: Key, _ hi: Key, leaving: (Key, Key)? = nil) -> Bool {
    let bottom = Key(Point(0, space.floor, 0)).y + 2
    guard bottom < lo.y else { return false }
    if lo.y - bottom > 128 { return true }
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        if let (a, b) = leaving, x >= a.x, x <= b.x, z >= a.z, z <= b.z { continue }
        for y in bottom..<lo.y where state(Key(x, y, z)) == .solid { return true }
      }
    }
    return false
  }

  func fits(_ p: Point, _ h: Point, checkBelow: Bool = true) -> Bool {
    let lo = Key(p - h)
    let hi = Key(p + h)
    guard !exhausted, p.y - h.y > space.floor, p.y + h.y < space.ceiling,
      !checkBelow || !hazardBelow(lo, hi)
    else { return false }
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        for y in lo.y...hi.y where !open(Key(x, y, z), lifting: false) { return false }
      }
    }
    return true
  }

  /// Sweep the entire box, including corners. Each subdivision tests its
  /// enclosing prism, hence can stop early but can never skip a touched voxel.
  func freeTravel(from p: Point, along v: Point, halfExtents h: Point, limit: Double) -> Double {
    guard !exhausted, p.sane, abs(v.length - 1) < 1e-5, h.sane, h.min() >= 0, h.max() <= 2,
      limit > 0, limit <= 100
    else { return 0 }
    let lift = ground && (p - launch).length < 0.04 && v.y > 0.999999
    var d = 0.0
    while d < limit {
      let next = min(limit, d + Key.size / 2)
      let a = p + v * d
      let b = p + v * next
      let l = Point(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)) - h
      let r = Point(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)) + h
      if (!lift && l.y <= space.floor) || r.y >= space.ceiling { return d }
      let lo = Key(l)
      let hi = Key(r)
      // If a new obstacle appears below us, retain the ability to turn
      // and leave. Never add another obstructed column to the footprint.
      if !lift && hazardBelow(lo, hi, leaving: (Key(p - h), Key(p + h))) { return d }
      for x in lo.x...hi.x {
        for z in lo.z...hi.z {
          for y in lo.y...hi.y where !open(Key(x, y, z), lifting: lift) { return d }
        }
      }
      d = next
    }
    return limit
  }

  func clear(_ a: Point, _ b: Point, _ h: Point) -> Bool {
    let d = (b - a).length
    guard fits(b, h) else { return false }
    if d < 1e-7 { return fits(a, h) }
    return freeTravel(from: a, along: (b - a) / d, halfExtents: h, limit: d) == d
  }
}

struct Sight: Sendable, Codable {
  var direction: Point
  var covered = false

  mutating func see(_ ray: Point) {
    if (direction * ray).sum() <= cos(15 * .pi / 180) { covered = true }
  }
}

struct Survey: Sendable {
  var volume: Volume
  var sightings: [Key: Sight] = [:]
  var covered = 0
  var last = -Double.infinity
  var coverage: Double { Double(covered) / Double(max(1, sightings.count)) }

  /// Integrate one vote per voxel per frame. The entire two-sigma band
  /// around a return is closed, even when another pixel sees past it.
  mutating func observe(_ view: DepthView, spin: Bool = false) {
    let w = view.width
    let h = view.height
    let lens = view.lens
    guard (1...8192).contains(w), (1...8192).contains(h), view.metres.count == w * h,
      view.camera.sane, (0.04...10).contains(lens.fx), (0.04...10).contains(lens.fy),
      (0...1).contains(lens.cx), (0...1).contains(lens.cy), lens.calibrated,
      (0...0.25).contains(view.relativeError), view.time.isFinite,
      spin || (view.time > last && view.time >= 0)
    else { return }
    if !spin { last = view.time }
    let p = view.camera.position
    let dx = view.camera.rotate(.init(1, 0, 0))
    let dy = view.camera.rotate(.init(0, -1, 0))
    let axis = view.camera.rotate(.init(0, 0, -1))
    var free = Set<Key>()
    var blocked = Set<Key>()
    let step = max(1, Int(ceil(sqrt(Double(w * h) / (spin ? 12000 : 4000)))))
    for y in stride(from: 0, to: h, by: step) {
      let row = axis + dy * (((Double(y) + 0.5) / Double(h) - lens.cy) / lens.fy)
      for x in stride(from: 0, to: w, by: step) {
        let z = Double(view.metres[y * w + x])
        guard z > 0, z <= 12 else { continue }
        let ray = (row + dx * (((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx)) * z
        let distance = ray.length
        guard distance <= 12 else { continue }
        let unit = ray / distance
        let edge = distance * (1 - 2 * view.relativeError)
        let end = p + ray
        let hit = Key(end)
        volume.overhead(end, uncertainty: 2 * view.relativeError * distance)
        if abs(end.y - volume.space.floor) < 0.04 {
          volume.floorReturns.insert(hit.column)
          if spin { volume.pad.insert(hit.column) }
        }
        if volume.ground && end.y > volume.space.floor + 0.04
          && end.y < volume.space.floor + Key.size + 0.04
        {
          volume.padObstacle.insert(hit.column)
        }
        if !spin && distance >= 0.35 && distance <= 5 && view.relativeError <= 0.10 {
          if var sight = sightings[hit] {
            if !sight.covered {
              sight.see(unit)
              if sight.covered {
                covered += 1
                sightings[hit] = sight
              }
            }
          } else if sightings.count < 150_000 {
            sightings[hit] = Sight(direction: unit)
          }
        }
        var s = 0.0
        while s < edge {
          free.insert(Key(p + unit * s))
          s += Key.size * 0.65
        }
        blocked.insert(hit)
        s = edge
        while s <= distance * (1 + 2 * view.relativeError) {
          blocked.insert(Key(p + unit * s))
          s += Key.size * 0.5
        }
      }
    }
    for key in free where !blocked.contains(key) { volume.mark(key, solid: false) }
    for key in blocked { volume.mark(key, solid: true) }
  }
}
