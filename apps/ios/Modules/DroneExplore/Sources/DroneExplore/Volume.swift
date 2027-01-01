import DroneKit
import Foundation

/// Immutable-by-value snapshots let the independent guard query the same map as planning.
struct Volume: FreeSpace {
  enum State { case unknown, free, solid }
  let space: ScanSpace
  let launch: Point
  // Negative = solid. Three distinct observations through it to re-open.
  var evidence = Tiles()
  var atlas: SurveyGrid?
  var speedCap = 1.5
  var mission: Mission?
  var parcel: Mission?
  var limit = Double.infinity
  var weak: Set<Key> = []
  var firstRange: [Key: Point] = [:]
  var support: [Key: Support] = [:]
  var recent = Set<Key>()
  // A ground reference carries the two errors from the SAME observation.
  // It can guide a photographic station. It is never a landing permission.
  struct Precision: Sendable {
    var capture, relative, scatter: Double
    func error(height: Double, bound: Double) -> Double {
      max(bound, capture) + 5 * max(scatter, relative * abs(height))
    }
  }
  var precision = [Key: Precision]()
  func stationError(at p: Point, currentBound: Double) -> Double {
    guard p.sane, currentBound.isFinite, currentBound >= 0 else { return .infinity }
    let column = Key(p).column
    guard let floor = terrain[column], let local = precision[column], p.y > floor else {
      return .infinity
    }
    return local.error(height: p.y - floor, bound: currentBound)
  }

  // Short-window diagnostics for the flight recorder. These must not
  // become a global admission criterion for future stations.
  var captures = [(time: Double, error: Double)]()
  var rangeError = 0.0
  var captureBound = 0.0
  var observation = -Double.infinity
  var poles: [Flat] = []
  var invalidPoles = false
  var floorReturns: Set<Key> = []
  var pad: Set<Key> = []
  var padObstacle: Set<Key> = []
  var padPeaks = [Key: Double]()
  var lintels: Set<Key> = []
  var allowed: [Key: Bool] = [:]
  var ground = true
  var padHeight: Double { measuredPad ?? space.floor }
  var measuredPad: Double?
  var terrain = [Key: Double]()
  var terrainError = [Key: Double]()

  func state(_ key: Key) -> State {
    let n = evidence[key]
    guard n != 0 else { return .unknown }
    return n > 0 ? .free : .solid
  }

  mutating func mark(
    _ key: Key, solid: Bool, band: Double? = nil, front: BandFront? = nil,
    origin: RayOrigin? = nil, through: Double? = nil
  ) {
    if !solid, allowed[key.column] == nil {
      allowed[key.column] = space.allows(key.centre.flat, margin: Key.size / sqrt(2))
    }
    evidence.vote(
      key, solid: solid, band: band, front: front, origin: origin, through: through)
    if solid {
      firstRange.removeValue(forKey: key)
      weak.remove(key)
    }
  }

  mutating func agree(_ key: Key, from position: Point) {
    guard state(key) == .unknown else { return }
    if let first = firstRange[key] {
      if (first - position).length >= 0.18 {
        mark(key, solid: false)
        weak.insert(key)
        firstRange.removeValue(forKey: key)
      }
    } else {
      firstRange[key] = position
    }
  }

  func permitted(_ a: Point, _ b: Point, _ h: Point) -> Bool {
    guard !invalidPoles, parcel?.allows(from: a, to: b, halfExtents: h) != false,
      mission?.allows(from: a, to: b, halfExtents: h) != false
    else {
      return false
    }
    for i in poles.indices {
      for j in i..<poles.count {
        let u = poles[j] - poles[i]
        let t = a.flat - poles[i]
        let delta = t - u * max(0, min(1, (u * t).sum() / max(1e-10, (u * u).sum())))
        if (delta * delta).sum().squareRoot() <= 2 + hypot(h.x, h.z) + (a - b).length {
          return false
        }
      }
    }
    return true
  }

  // A lintel needs a measured surface below the ceiling. Projecting the
  // uncertainty band itself downwards would seal the floor under noisy ceilings.
  mutating func overhead(_ p: Point, uncertainty: Double) {
    if !space.throughDoorways && p.y > space.floor + 1.8 && p.y < space.ceiling - 0.18 - uncertainty
    {
      lintels.insert(Key(p).column)
    }
  }

  // Fit the grade to paired samples on opposite sides of the pad.
  // A local bump must never define its own reference plane. Keep the
  // launch height fixed and fall back to flat if the grade is uncertain.
  mutating func resolvePad() {
    let centre = Key(launch).column
    func gradient(_ axis: Key) -> Double {
      var slopes = [Double]()
      for i: Int32 in 3...6 {
        for j: Int32 in -2...2 {
          let offset = Key(i * axis.x + j * axis.z, 0, i * axis.z + j * axis.x)
          let other = Key(-offset.x, 0, -offset.z)
          if let a = terrain[centre + offset], let b = terrain[centre + other] {
            slopes.append((a - b) / (2 * Double(i) * Key.size))
          }
        }
      }
      guard slopes.count >= 12 else { return 0 }
      slopes.sort()
      guard slopes[slopes.count * 3 / 4] - slopes[slopes.count / 4] < 0.025 else { return 0 }
      return slopes[slopes.count / 2]
    }
    let grade = Flat(gradient(Key(1, 0, 0)), gradient(Key(0, 0, 1)))
    let gentle = (grade * grade).sum().squareRoot() <= 0.05
    for (cell, peak) in padPeaks {
      let d = cell.centre.flat - centre.centre.flat
      let rise = gentle ? min(0.04, (d * grade).sum()) : 0
      if peak > padHeight + rise + 0.04 { padObstacle.insert(cell) }
    }
  }

  mutating func mesh(_ scan: SpinScan) throws {
    guard scan.vertices.count <= 2_000_000, scan.triangles.count <= 6_000_000,
      scan.triangles.count.isMultiple(of: 3)
    else { throw DroneFailure.refused("Mesh size") }
    for vertex in scan.vertices {
      let p = Point(vertex)
      guard p.sane else { throw DroneFailure.refused("Vertex") }
      if p.y > padHeight - 0.04 && p.y < padHeight + Key.size + 0.04 {
        let col = Key(p).column
        padPeaks[col] = max(p.y, padPeaks[col] ?? -.infinity)
      }
      overhead(p, uncertainty: 0)
      atlas?.obstruct(p)
      mark(Key(p), solid: true)
    }
    resolvePad()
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
          let sample = a + (b * Double(j) + c * Double(k)) / Double(n)
          atlas?.obstruct(sample)
          mark(Key(sample), solid: true)
        }
      }
    }
  }

  /// The floor is a support surface only for a supervised vertical lift at the
  /// measured pad. A pad column needs a range return at floor height and free
  /// evidence all the way up. Never waive an obstacle in the same column.
  func open(_ key: Key, lifting: Bool) -> Bool {
    guard allowed[key.column] == true, !lintels.contains(key.column) else { return false }
    if lifting && key.y <= Key(Point(0, padHeight + 0.04, 0)).y {
      return evidence.intact(key.tile) && pad.contains(key.column)
        && !padObstacle.contains(key.column)
    }
    if evidence[key] == 1 { return true }
    if !lifting, let atlas, evidence.intact(key.tile), evidence[key] == 0 {
      // Fine unknowns can be proved by a complete enclosing coarse
      // observation. Never override a solid or a lost page.
      let r = Key.size / 2
      return atlas.covers(key.centre - r, key.centre + r)
    }
    return false
  }

  /// Require recent or spin evidence of a level floor in every touchdown
  /// column, and an empty shaft above the surface uncertainty layer.
  func canLand(_ p: Point, _ box: Point) -> Bool {
    guard fits(p, box) else { return false }
    let low = Key(p - box)
    let high = Key(p + box)
    let bottom = Key(Point(0, padHeight + Key.size + 0.04, 0)).y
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

  // Use the same two floor voxels as at the lowest point of the
  // outline. Only this extra check below a cruise path uses them.
  // Both the body sweep and the landing shaft still test occupancy.
  func obstacleStart(_ column: Key, bottom: Int32) -> Int32 {
    guard let level = terrain[column] else { return bottom }
    return max(bottom, Key(Point(0, level, 0)).y + 2)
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
        let start = obstacleStart(Key(x, 0, z), bottom: bottom)
        if start >= lo.y { continue }
        for y in start..<lo.y where state(Key(x, y, z)) == .solid { return true }
      }
    }
    return false
  }

  func fits(_ p: Point, _ h: Point, checkBelow: Bool = true) -> Bool {
    let lo = Key(p - h)
    let hi = Key(p + h)
    guard permitted(p, p, h), p.y - h.y > space.floor, p.y + h.y < min(limit, space.ceiling),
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
    guard p.sane, abs(v.length - 1) < 1e-5, h.sane, h.min() >= 0, h.max() <= 10,
      limit > 0, limit <= 100
    else { return 0 }
    // The guard checks the vertical excursion and also the braking sweep of
    // each measured velocity, including visual drift on the stationary pad.
    // For a rising sweep entirely inside the launch radius, prove the whole
    // enclosing vertical shaft. Still require every pad and obstacle check.
    let onPad = ground && (p - launch).length < 0.04
    if onPad && v.y > 0 && v.y <= 0.999999 && (p + v * limit - launch).length < 0.04 {
      let enclosing = h + Point(abs(v.x), 0, abs(v.z)) * limit
      let rise = v.y * limit
      guard rise > 0, permitted(p, p + v * limit, h),
        freeTravel(from: p, along: Point(0, 1, 0), halfExtents: enclosing, limit: rise) == rise
      else { return 0 }
      return limit
    }
    let lift = onPad && v.y > 0.999999
    if !lift, let atlas {
      guard p.y - h.y > space.floor,
        max(p.y, p.y + v.y * limit) + h.y < min(space.ceiling, self.limit),
        permitted(p, p + v * limit, h)
      else { return 0 }
      var progress = 0.0
      while progress < limit {
        let n = min(limit, progress + 0.48)
        let a = p + v * progress
        let b = p + v * n
        let low = Point(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)) - h
        let high = Point(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)) + h
        guard atlas.covers(low, high), evidence.intact(from: low, to: high) else { return progress }
        progress = n
      }
      return limit
    }
    var d = 0.0
    var previous: (Key, Key)?
    let within = permitted(p, p + v * limit, h)
    while d < limit {
      let next = min(limit, d + Key.size / 2)
      let a = p + v * d
      let b = p + v * next
      let l = Point(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)) - h
      let r = Point(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)) + h
      if (!lift && l.y <= space.floor) || r.y >= min(space.ceiling, self.limit)
        || (!within && !permitted(p, b, h))
      {
        return d
      }
      let lo = Key(l)
      let hi = Key(r)
      if let (l, r) = previous, l == lo, r == hi {
        d = next
        continue
      }
      // If a new obstacle appears below us, retain the ability to turn
      // and leave. Never add another obstructed column to the footprint.
      if !lift && hazardBelow(lo, hi, leaving: (Key(p - h), Key(p + h))) { return d }
      for x in lo.x...hi.x {
        for z in lo.z...hi.z {
          // Adjacent swept prisms overlap. Read only the faces that
          // entered this segment. Snapshot evidence is immutable.
          var bottom = lo.y
          var top = hi.y
          if let (l, r) = previous, x >= l.x, x <= r.x, z >= l.z, z <= r.z {
            if lo.y < l.y {
              top = min(top, l.y - 1)
            } else if hi.y > r.y {
              bottom = max(bottom, r.y + 1)
            } else {
              continue
            }
          }
          for y in bottom...top {
            let k = Key(x, y, z)
            if open(k, lifting: lift) { continue }
            // Interior voxels may be skipped on later subdivisions.
            // Pay for the entire swept box before skipping this cell.
            guard !lift, !ground, allowed[k.column] == true, !lintels.contains(k.column),
              let front = evidence.front(k),
              front.clears(k, from: p, to: p + v * limit, half: h)
            else { return d }
          }
        }
      }
      previous = (lo, hi)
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

// The original DroneKit has no stereo grid. The concrete field takes
// precedence when linked with the depth-aware kit.
private protocol StereoGrid {}
extension DepthView: StereoGrid {}
extension StereoGrid {
  fileprivate var possibleObstacles: [Float]? { nil }
}

struct Survey: Sendable {
  var volume: Volume

  struct Warning: Sendable {
    let origin: Point
    let end: Point
    let bound: Double

    // The same voxel can contain two different edges. For a promotion
    // require the rays to intersect inside that voxel within a pixel in
    // each view. Collinear observations must agree on the endpoint.
    func agrees(_ other: Warning, _ key: Key, pixel: Double) -> Bool {
      guard (origin - other.origin).length >= 0.18 else { return false }
      let a = end - origin, b = other.end - other.origin
      let tolerance = (a.length + b.length) * pixel
      if (end - other.end).length <= tolerance { return true }
      let u = a / a.length, v = b / b.length
      let cosine = (u * v).sum()
      let det = 1 - cosine * cosine
      guard det > pixel * pixel else { return false }
      let delta = other.origin - origin
      let x = (delta * u).sum(), y = (delta * v).sum()
      let t = (x - cosine * y) / det, s = (cosine * x - y) / det
      guard t > 0, s > 0 else { return false }
      let first = origin + u * t, second = other.origin + v * s
      return (first - key.centre).length < Key.size && (second - key.centre).length < Key.size
        && Key(first) == key && Key(second) == key && (first - second).length <= tolerance
    }

    // The nearer extent of the measured interval must pass the whole
    // voxel. Require a central crossing of the suspect point itself
    // and independent positions even after both position allowances.
    func disproved(from p: Point, along ray: Point, edge: Double, uncertainty: Double) -> Bool {
      guard (p - origin).length >= 0.18 + bound + uncertainty else { return false }
      let v = end - p
      let distance = (v * ray).sum()
      return distance > 0 && edge > distance + Key.size * sqrt(3)
        && (v - ray * distance).length < Key.size / 4
    }
  }

  private(set) var possible = [Key: Warning]()
  var sightings: [Key: Sight] = [:]
  var texture: [Key: Double] = [:]
  var landmarks = LandmarkField()
  var surfaces = SurfaceEvidence()
  var newlyClosed = [Key]()
  var covered = 0, requested = 0
  var last = -Double.infinity
  var coverage: Double { Double(covered) / Double(max(1, requested)) }

  /// Reordering or skipping an area must not inherit its percentage.
  /// Preserve its angular witnesses for discovery and later batteries.
  mutating func recount() {
    covered = 0
    requested = 0
    for (key, sight) in sightings where volume.scans(key.centre) {
      requested += 1
      if sight.covered { covered += 1 }
    }
  }

  // Walk cell boundaries, including short corner crossings between free samples.
  // A single doubtful return can withhold new evidence but cannot revoke old air.
  private func unobstructed(
    _ origin: Point, _ unit: Point, _ limit: Double
  ) -> (clear: Double, stop: Key?) {
    guard !possible.isEmpty else { return (limit, nil) }
    var key = Key(origin)
    let sign = Point(unit.x < 0 ? -1 : 1, unit.y < 0 ? -1 : 1, unit.z < 0 ? -1 : 1)
    let delta = sign * Key.size / unit
    var next = (key.centre + sign * (Key.size / 2) - origin) / unit
    for i in 0..<3 where unit[i] == 0 { next[i] = .infinity }
    var entry = 0.0
    while entry < limit {
      if possible[key] != nil {
        return (max(0, entry), key)
      }
      entry = next.min()
      if entry == next.x {
        key.x += Int32(sign.x)
        next.x += delta.x
      } else if entry == next.y {
        key.y += Int32(sign.y)
        next.y += delta.y
      } else {
        key.z += Int32(sign.z)
        next.z += delta.z
      }
    }
    return (limit, nil)
  }

  /// Integrate one vote per voxel per frame. The entire two-sigma band
  /// around a return is closed, even when another pixel sees past it.
  mutating func observe(_ view: DepthView, spin: Bool = false) {
    observe(view, spin: spin, possibleObstacles: view.possibleObstacles)
  }

  mutating func observe(_ view: DepthView, spin: Bool = false, possibleObstacles: [Float]?) {
    let w = view.width
    let h = view.height
    let lens = view.lens
    guard (1...8192).contains(w), (1...8192).contains(h), view.metres.count == w * h,
      possibleObstacles == nil || possibleObstacles?.count == w * h,
      view.camera.sane, (0.04...10).contains(lens.fx), (0.04...10).contains(lens.fy),
      (0...1).contains(lens.cx), (0...1).contains(lens.cy), lens.calibrated,
      (0...0.25).contains(view.relativeError), view.time.isFinite,
      spin || (view.time > last && view.time >= 0)
    else { return }
    guard let bound = view.positionBound, (0...2).contains(bound) else { return }
    if !spin { last = view.time }
    let p = view.camera.position
    if let quality = view.texture, (0...1).contains(quality) {
      texture[Key(p).tile] = quality
    }
    if !spin {
      newlyClosed.removeAll(keepingCapacity: true)
      volume.observation = view.time
      volume.captures.removeAll { view.time - $0.time > 2 }
      if volume.captures.count >= 64 { volume.captures.removeFirst() }
      volume.captures.append((view.time, bound))
      volume.captureBound = volume.captures.map(\.error).max() ?? bound
      volume.rangeError = view.relativeError
      volume.recent.removeAll(keepingCapacity: true)
    }
    if view.poles.count > 32 {
      volume.invalidPoles = true
      return
    }
    for pole in view.poles {
      guard (pole * pole).sum() < 1e8 else {
        volume.invalidPoles = true
        return
      }
      if !volume.poles.contains(pole) {
        guard volume.poles.count < 32 else {
          volume.invalidPoles = true
          return
        }
        volume.poles.append(pole)
      }
    }
    if !spin { landmarks.observe(view) }
    let dx = view.camera.rotate(.init(1, 0, 0))
    let dy = view.camera.rotate(.init(0, -1, 0))
    let axis = view.camera.rotate(.init(0, 0, -1))
    var blocked = Set<Key>()
    var disputed = Set<Key>(), resolved = Set<Key>()
    // Collect every suspect endpoint before casting any rays. Re-observing
    // the same voxel requires the same displacement as independent clear ranges.
    if !spin, let hints = possibleObstacles {
      // Hints come from the 480-wide stereo image, before grid sampling.
      let pixel = 1 / (480 * lens.fx)
      for i in hints.indices where hints[i] > 0 && hints[i] <= 2.5 {
        let u = ((Double(i % w) + 0.5) / Double(w) - lens.cx) / lens.fx
        let v = ((Double(i / w) + 0.5) / Double(h) - lens.cy) / lens.fy
        let end = p + (axis + dx * u + dy * v) * Double(hints[i])
        let k = Key(end)
        let warning = Warning(origin: p, end: end, bound: bound)
        disputed.insert(k)
        if let first = possible[k] {
          if first.agrees(warning, k, pixel: pixel) {
            blocked.insert(k)
            volume.atlas?.obstruct(k.centre)
          }
        } else {
          possible[k] = warning
        }
      }
    }
    if volume.atlas != nil {
      volume.atlas?.observe(view, spin: spin)
      if !spin && (p - volume.launch).length > 2.5 { return }
    }
    var supports = [Key: Support]()
    let ranges = view.clearRanges
    let hasRanges = ranges?.metres.count == w * h && ranges?.confidence.count == w * h
    var candidates = Set<Key>()
    // A grazing ray can pass beside a leg. Require stereo to cross the
    // inscribed sphere. The denser phone sweep can resolve half that radius.
    let radius = spin ? Key.size / 4 : Key.size / 2
    func crosses(_ key: Key, _ unit: Point, _ limit: Double) -> Bool {
      if !spin && possibleObstacles == nil { return true }
      let offset = key.centre - p
      let along = (unit * offset).sum()
      return along >= 0 && along < limit && (offset - unit * along).length < radius
    }
    var free = Set<Key>()
    // Two separated observations count as a hit even under an overlapping band.
    var hits = blocked
    let explained: Set<Int> =
      spin || volume.atlas != nil ? [] : surfaces.match(view, volume: volume)
    var fronts = [Key: BandFront]()
    var full = Set<Key>()
    var bands = [Key: Double]()
    var through = [Key: Double]()
    let origin = spin ? nil : RayOrigin(position: p, bound: bound)
    // Decimation drops the last row of an even-sized nadir image, the
    // only returns covering the near edge at the mechanical pitch limit.
    let detailed = spin || (axis.y < -0.94 && (p - volume.launch).length < 2.5)
    let step = max(1, Int(ceil(sqrt(Double(w * h) / (detailed ? 12000 : 4000)))))
    for y in stride(from: 0, to: h, by: step) {
      let row = axis + dy * (((Double(y) + 0.5) / Double(h) - lens.cy) / lens.fy)
      for x in stride(from: 0, to: w, by: step) {
        let z = Double(view.metres[y * w + x])
        let direction = row + dx * (((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx)
        if z == 0, hasRanges, let ranges, (0.85...1).contains(ranges.confidence[y * w + x]) {
          let d = Double(ranges.metres[y * w + x])
          if d.isFinite && d > 0 {
            let length = direction.length
            let far = min(6, d * length * (1 - 2 * view.relativeError) - bound)
            let clear = unobstructed(p, direction / length, far).clear
            var r = 0.0
            while r + Key.size < clear {
              let key = Key(p + direction * (r / length))
              if crosses(key, direction / length, clear) { candidates.insert(key) }
              r += Key.size * 0.65
            }
          }
        }
        guard z > 0, z <= 12 else { continue }
        let ray = direction * z
        let distance = ray.length
        guard distance <= 12 else { continue }
        let unit = ray / distance
        let edge = max(0, distance * (1 - 2 * view.relativeError) - bound)
        let end = p + ray
        let hit = Key(end)
        if unit.y < -0.55, bound < 0.30 {
          supports[hit.column, default: Support(seen: spin ? -1 : view.time)].add(
            end.y, sigma: view.relativeError * distance)
        }
        volume.overhead(end, uncertainty: 2 * view.relativeError * distance)
        if abs(end.y - volume.padHeight) < 0.04 {
          volume.floorReturns.insert(hit.column)
          if spin { volume.pad.insert(hit.column) }
        }
        if volume.ground && end.y > volume.padHeight + (spin ? -0.04 : 0.04)
          && end.y < volume.padHeight + Key.size + 0.04
        {
          volume.padPeaks[hit.column] = max(end.y, volume.padPeaks[hit.column] ?? -.infinity)
          if !spin { volume.padObstacle.insert(hit.column) }
        }
        if !spin && distance >= 0.35 && distance <= 5 && view.relativeError <= 0.10
          && volume.scans(hit.centre)
        {
          if var sight = sightings[hit] {
            if !sight.covered {
              sight.see(unit)
              if sight.covered {
                covered += 1
                sightings[hit] = sight
              }
            }
          } else {
            requested += 1
            sightings[hit] = Sight(direction: unit)
          }
        }
        let error = distance * (2 * view.relativeError) + bound
        if volume.atlas == nil { surfaces.hit(end, error: error) }
        var s = 0.0
        let (clear, stop) = unobstructed(p, unit, edge)
        if let stop, !spin, view.relativeError <= 0.10, !disputed.contains(stop),
          possible[stop]?.disproved(from: p, along: unit, edge: edge, uncertainty: bound) == true
        {
          resolved.insert(stop)
        }
        while s < clear {
          let cell = Key(p + unit * s)
          if crosses(cell, unit, clear) {
            free.insert(cell)
            // A band-only veto may be lifted early only by a central ray
            // that still clears the far corner after clipping at any hint.
            if !spin, volume.state(cell) == .solid,
              (cell.centre - p).length + Key.size * sqrt(3) / 2 < clear
            {
              through[cell] = min(through[cell] ?? .infinity, error)
            }
          }
          s += Key.size * 0.65
        }
        blocked.insert(hit)
        if !spin { hits.insert(hit) }
        let matched = explained.contains(y * w + x)
        s = edge
        while s <= distance * (1 + 2 * view.relativeError) + bound {
          let cell = Key(p + unit * s)
          blocked.insert(cell)
          if !spin {
            bands[cell] = min(bands[cell] ?? .infinity, error)
            if matched {
              let offset = edge - ((cell.centre - p) * unit).sum()
              let cut = BandFront(normal: unit, offset: offset)
              fronts[cell] = fronts[cell]?.including(cut) ?? cut
            } else {
              full.insert(cell)
            }
          }
          s += Key.size * 0.5
        }
      }
    }
    if spin, let c = supports[Key(volume.launch).column], c.count >= 3,
      abs(c.height - volume.launch.y) <= 0.15
    {
      volume.measuredPad = c.height
      for (k, s) in supports where abs(s.height - c.height) < 0.04 {
        volume.pad.insert(k)
        volume.floorReturns.insert(k)
      }
    }
    for (k, s) in supports {
      volume.support[k] = spin ? s : s.paired(with: volume.support[k])
      // Only follow gently connected support out from the launch elevation.
      // A shelf or table must never raise the floor beneath an emergency descent.
      let distance = (k.centre.flat - volume.launch.flat)
      let radius = (distance * distance).sum().squareRoot()
      let base = volume.padHeight
      if abs(s.height - base) <= 0.05 + min(0.2, radius * 0.05), s.high - s.low < 0.16 {
        // Keep the most precise ground reference. A running minimum
        // drifts downwards as more noisy frames arrive. Never accept
        // a step up from a previously established lower surface.
        let error = max(s.error, (s.high - s.low) / 2)
        let sample = Volume.Precision(capture: bound, relative: view.relativeError, scatter: error)
        if error < (volume.terrainError[k] ?? .infinity),
          s.height <= (volume.terrain[k] ?? .infinity) + 0.04
        {
          volume.precision[k] = sample
          volume.terrain[k] = s.height
          volume.terrainError[k] = error
        }
      }
      if !spin { volume.recent.insert(k) }
    }
    for key in free where !blocked.contains(key) {
      volume.mark(key, solid: false, origin: origin, through: through[key])
      if volume.state(key) == .free { surfaces.remove(key) }
      volume.weak.remove(key)
    }
    for key in candidates where !blocked.contains(key) { volume.agree(key, from: p) }
    // A clearing witness only retires the warning. Later pictures must
    // still earn their own free votes, independent of pixel order.
    for key in resolved where !blocked.contains(key) {
      possible.removeValue(forKey: key)
    }
    for key in blocked {
      if hits.contains(key) { possible.removeValue(forKey: key) }
      if !spin, volume.atlas == nil, volume.state(key) == .free { newlyClosed.append(key) }
      volume.mark(
        key, solid: true, band: hits.contains(key) ? nil : bands[key],
        front: hits.contains(key) || full.contains(key) ? nil : fronts[key])
    }
    volume.evidence.focus(near: p)
  }
}
