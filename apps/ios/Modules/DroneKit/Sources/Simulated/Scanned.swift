import DroneKit
import Foundation

/// A real room from its finished scan, as small coloured blocks. Where the scan has a hole there is
/// nothing to see and nothing to bump into, so a flight here says little about a real one there.
public struct ScannedRoom: Sendable {
  public private(set) var low: SIMD3<Double>
  /// The edge of a block, in metres.
  public let step: Double
  let size: SIMD3<Int>
  /// Red, green and blue with the top byte set. Zero is air.
  private(set) var cells: [UInt32]
  /// Blocks to the nearest solid one, as the larger of the three distances. Zero is solid.
  private var near: [UInt8] = []
  private static let reach: UInt8 = 24

  public var solid: Int { cells.reduce(0) { $0 + ($1 == 0 ? 0 : 1) } }

  /// Two and a half centimetres, and coarser only where a place would take too much memory.
  public init?(from low: SIMD3<Double>, to high: SIMD3<Double>, step: Double = 0.025, most: Int = 12_000_000) {
    let span = high - low
    guard span.min() > 0, span.max() < 200, (low * low).sum() < 1e6, step > 0.001, most > 0 else { return nil }
    let edge = max(step, pow(span.x * span.y * span.z / Double(most), 1.0 / 3) * 1.02)
    self.low = low
    self.step = edge
    size = SIMD3<Int>((span / edge).rounded(.up)) &+ 1
    cells = .init(repeating: 0, count: size.x * size.y * size.z)
  }

  private func index(_ c: SIMD3<Int>) -> Int? {
    guard c.min() >= 0, c.x < size.x, c.y < size.y, c.z < size.z else { return nil }
    return (c.y * size.z + c.z) * size.x + c.x
  }
  private func cell(_ p: V) -> SIMD3<Int> { SIMD3<Int>(((p - low) / step).rounded(.down)) }

  /// `colour` gets the weights of the second and third corner, and answers 0xRRGGBB.
  public mutating func add(
    _ a: SIMD3<Double>, _ b: SIMD3<Double>, _ c: SIMD3<Double>,
    colour: (Double, Double) -> UInt32
  ) {
    let u = b - a
    let v = c - a
    let longest = max((u * u).sum(), (v * v).sum(), ((v - u) * (v - u)).sum()).squareRoot()
    guard longest.isFinite, longest < 100 else { return }
    let parts = max(1, Int((longest / (step * 0.5)).rounded(.up)))
    for i in 0...parts {
      for j in 0...(parts - i) {
        let s = Double(i) / Double(parts)
        let t = Double(j) / Double(parts)
        guard let k = index(cell(a + u * s + v * t)) else { continue }
        cells[k] = 0xff00_0000 | colour(s, t) & 0xff_ffff
      }
    }
  }

  /// Once, after the last triangle.
  public mutating func finish() {
    near = cells.map { $0 == 0 ? Self.reach : 0 }
    // The larger of three distances is one pass along each axis, one after the other.
    let strides = [1, size.x, size.x * size.z]
    let counts = [size.x, size.z, size.y]
    for axis in 0..<3 {
      let n = counts[axis]
      let stride = strides[axis]
      let others = (0..<3).filter { $0 != axis }
      var line = [UInt8](repeating: 0, count: n)
      near.withUnsafeMutableBufferPointer { field in
        for i in 0..<counts[others[0]] {
          for j in 0..<counts[others[1]] {
            let base = i * strides[others[0]] + j * strides[others[1]]
            for k in 0..<n { line[k] = field[base + k * stride] }
            guard line.contains(where: { $0 < Self.reach }) else { continue }
            for k in 0..<n {
              // Along this axis the distance is the larger of how far along and how far aside.
              var best = line[k]
              var d = 1
              while d < Int(best) {
                if k >= d { best = min(best, max(line[k - d], UInt8(d))) }
                if k + d < n { best = min(best, max(line[k + d], UInt8(d))) }
                d += 1
              }
              field[base + k * stride] = best
            }
          }
        }
      }
    }
  }

  public mutating func move(by shift: SIMD3<Double>) { low += shift }

  /// The middle of the widest piece of floor with air over it, and how far that air reaches.
  public func widestSpot(from bottom: Double = 0.08, to top: Double = 1.6) -> (x: Double, z: Double, reach: Double)? {
    func row(_ y: Double) -> Int { min(size.y - 1, max(0, Int(((y - low.y) / step).rounded(.down)))) }
    var reach = [Double](repeating: 0, count: size.x * size.z)
    for z in 1..<(size.z - 1) {
      for x in 1..<(size.x - 1) {
        func solid(_ y: Int) -> Bool { cells[(y * size.z + z) * size.x + x] != 0 }
        if (row(-bottom)...row(bottom)).contains(where: solid), !(row(bottom) + 1...row(top)).contains(where: solid) {
          reach[z * size.x + x] = .infinity
        }
      }
    }
    // Two sweeps with straight and diagonal steps: at most 8% from the true distance.
    let cross = 2.0.squareRoot()
    func settle(_ x: Int, _ z: Int, _ others: [(Int, Int, Double)]) {
      let k = z * size.x + x
      for (dx, dz, d) in others { reach[k] = min(reach[k], reach[(z + dz) * size.x + x + dx] + d) }
    }
    for z in 1..<(size.z - 1) {
      for x in 1..<(size.x - 1) { settle(x, z, [(-1, 0, 1), (0, -1, 1), (-1, -1, cross), (1, -1, cross)]) }
    }
    for z in (1..<(size.z - 1)).reversed() {
      for x in (1..<(size.x - 1)).reversed() { settle(x, z, [(1, 0, 1), (0, 1, 1), (1, 1, cross), (-1, 1, cross)]) }
    }
    guard let k = reach.indices.max(by: { reach[$0] < reach[$1] }), reach[k] > 0, reach[k].isFinite else { return nil }
    return (low.x + (Double(k % size.x) + 0.5) * step, low.z + (Double(k / size.x) + 0.5) * step, reach[k] * step)
  }

  /// Where the room around a spot ends: west, east, north, south. Looked for above the doors, so an
  /// open door doesn't make it larger. Nil where the scan shows no wall.
  public func walls(x: Double, z: Double, heights: [Double]) -> [Double?] {
    [(0, -1.0), (0, 1.0), (2, -1.0), (2, 1.0)].map { axis, side in
      var ends = [Double]()
      for y in heights {
        for i in -44...44 {
          let angle = Double(i) * .pi / 180
          var ray = V.zero
          ray[axis] = side * cos(angle)
          ray[2 - axis] = sin(angle)
          guard let hit = hit(from: V(x, y, z), along: ray) else {
            ends.append(.infinity)
            continue
          }
          // A wall alongside says nothing about the one ahead.
          if hit.axis == axis { ends.append(hit.t * cos(angle)) }
        }
      }
      guard !ends.isEmpty else { return nil }
      // Past a lamp, and not out through a gap.
      let far = ends.sorted()[ends.count * 7 / 10]
      return far.isFinite ? (axis == 0 ? x : z) + side * far : nil
    }
  }

  /// How far along `ray` from `origin` the first block is, which side was hit, and its colour.
  func hit(from origin: V, along ray: V, beyond start: Double = 0) -> (t: Double, axis: Int, colour: UInt32)? {
    let high = low + V(size) * step
    var t = start
    var leave = Double.infinity
    var axis = 1
    for i in 0..<3 {
      if ray[i] == 0 {
        if origin[i] < low[i] || origin[i] >= high[i] { return nil }
        continue
      }
      let a = (low[i] - origin[i]) / ray[i]
      let b = (high[i] - origin[i]) / ray[i]
      if min(a, b) > t {
        t = min(a, b)
        axis = i
      }
      leave = min(leave, max(a, b))
    }
    guard t < leave else { return nil }
    var at = cell(origin + ray * t)
    for i in 0..<3 { at[i] = min(size[i] - 1, max(0, at[i])) }
    while true {
      guard let k = index(at) else { return nil }
      let gap = Int(near[k])
      if gap == 0 { return (t, axis, cells[k]) }
      // Everything closer than `gap` blocks is air: go to the edge of that cube.
      var next = Double.infinity
      for i in 0..<3 where ray[i] != 0 {
        let wall = ray[i] > 0 ? at[i] + gap : at[i] - gap + 1
        let s = (low[i] + Double(wall) * step - origin[i]) / ray[i]
        if s < next {
          next = s
          axis = i
        }
      }
      guard next < leave, next.isFinite else { return nil }
      t = max(t, next)
      let p = origin + ray * t
      let before = at
      at = cell(p)
      // Rounding must not hold the ray at the side it just crossed.
      at[axis] = ray[axis] > 0 ? before[axis] + gap : before[axis] - gap
      for i in 0..<3 where i != axis {
        at[i] = min(before[i] + gap - 1, max(before[i] - gap + 1, at[i]))
      }
    }
  }

  /// Air around a box, up to its largest reach. The floor itself doesn't count.
  func clearance(at p: V, halfExtents h: V, above floor: Double) -> Double {
    let c = cell(p)
    let most = Double(Self.reach) * step
    guard let k = index(c) else { return most }
    // No block is closer than this, whichever way it lies.
    let sure = Double(max(0, Int(near[k]) - 1)) * step - h.max()
    if sure > 0.3 { return sure }
    let a = cell(p - h - 0.3)
    let b = cell(p + h + 0.3)
    var best = 0.3
    for y in max(0, a.y)...max(0, min(size.y - 1, b.y)) {
      let bottom = low.y + Double(y) * step
      if bottom < floor { continue }
      for z in max(0, a.z)...max(0, min(size.z - 1, b.z)) {
        for x in max(0, a.x)...max(0, min(size.x - 1, b.x)) {
          guard cells[(y * size.z + z) * size.x + x] != 0 else { continue }
          let corner = low + V(Double(x), Double(y), Double(z)) * step
          var gap = V.zero
          for i in 0..<3 { gap[i] = max(0, max(corner[i] - p[i], p[i] - corner[i] - step) - h[i]) }
          best = min(best, (gap * gap).sum().squareRoot())
        }
      }
    }
    return best
  }

  func touches(from a: V, to b: V, halfExtents h: V, above floor: Double) -> Bool {
    let d = b - a
    let parts = max(1, Int(((d * d).sum().squareRoot() / (step * 0.5)).rounded(.up)))
    guard parts < 10_000 else { return true }
    return (0...parts).contains {
      clearance(at: a + d * (Double($0) / Double(parts)), halfExtents: h, above: floor) <= 0
    }
  }
}

extension SimulatedWorld {
  /// Blocks this low are the floor and its unevenness.
  static let skirting = 0.06

  /// `room` must stand with its floor at zero, its walls along X and Z, and the launch spot at the
  /// origin. `space` is the room around that spot.
  /// A ceiling the scan didn't see is a plain one.
  public init(scanned room: ScannedRoom, space: ScanSpace, ceiling: Bool = true, seed: UInt64 = 1) {
    home = 100
    self.seed = seed
    self.space = space
    doorway = nil
    let a = space.outline[0]
    let b = space.outline[2]
    // There is a floor even where the scan has a hole in it.
    boxes = [SimBox(V(a.x - 4, -0.15, a.y - 4), V(b.x + 4, -0.05, b.y + 4), .blank, 0x55524c)]
    if !ceiling {
      boxes.append(SimBox(V(a.x - 4, space.ceiling, a.y - 4), V(b.x + 4, space.ceiling + 0.1, b.y + 4), .blank, 0xb9b4a8))
    }
    calm = true
    scanned = room
  }

  func bumps(from a: V, to b: V, halfExtents h: V) -> Bool {
    boxes.dropFirst().contains { $0.intersects(from: a, to: b, halfExtents: h) }
      || scanned?.touches(from: a, to: b, halfExtents: h, above: Self.skirting) == true
  }
}
