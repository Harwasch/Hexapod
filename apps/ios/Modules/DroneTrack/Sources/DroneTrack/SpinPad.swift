import DroneKit
import Foundation

/// Only used with an explicit hard sensor bound, never a sigma. The simulated
/// phone's spin transfer is z_measured = z_true * (1 + noise), |noise| <= 0.012.
/// Intersect the possible support intervals, retaining common pose error on
/// every ray. There is no independence assumption or division by sqrt(count).
struct SpinPad: Sendable {
  static let step = 0.16
  static let side = 16
  let origin: SIMD3<Double>
  private struct Cell: Sendable {
    var low = -Double.infinity, high = Double.infinity
    var first = Double.infinity, last = -Double.infinity
    var minimum = Double.infinity, maximum = -Double.infinity
    var count = 0
    var value: Double { (low + high) / 2 }
    var valid: Bool {
      count >= 2 && last > first && high >= low && high - low <= 0.10 && maximum - minimum <= 0.10
    }
  }
  private var cells = [Cell](repeating: Cell(), count: SpinPad.side * SpinPad.side)
  var intervals: [Double] = []

  init?(frames: [SpinScan.Keyframe], home: SIMD3<Double>, limit: Double) {
    guard (0...0.05).contains(limit), (home * home).sum() < 1e8, frames.count >= 2 else { return nil }
    let radius = Double(Self.side) * Self.step / 2
    origin = home - SIMD3(radius, 0, radius)
    var stamps = Set<Double>()
    for key in frames {
      let d = key.depth
      guard d.camera.isDownward, d.time.isFinite, d.time >= 0, key.picture.time == d.time,
        stamps.insert(d.time).inserted, let bound = d.positionBound, (0...0.05).contains(bound),
        (0...limit).contains(d.relativeError), d.lens.calibrated, d.metres.count <= 65536,
        d.lens.checked(d.width, d.height, count: d.metres.count) != nil else { return nil }
      for (i, z) in d.metres.enumerated() where z > 0 && z.isFinite {
        let u = ((Double(i % d.width) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
        let v = (d.lens.cy - (Double(i / d.width) + 0.5) / Double(d.height)) / d.lens.fy
        let ray = d.camera.padRotate([u, v, -1]) * Double(z)
        let hit = d.camera.position + ray
        guard let index = index(hit) else { continue }
        let scale = limit / (1 - limit)
        let error = bound + abs(ray.y) * scale
        cells[index].minimum = min(cells[index].minimum, hit.y)
        cells[index].maximum = max(cells[index].maximum, hit.y)
        // Only a ray that remains inside this cell throughout its horizontal
        // uncertainty can count as support. Edge rays can still veto it.
        let delta = hit - origin
        let x = delta.x.truncatingRemainder(dividingBy: Self.step)
        let offsetZ = delta.z.truncatingRemainder(dividingBy: Self.step)
        guard min(x, Self.step - x) > bound + abs(ray.x) * scale,
          min(offsetZ, Self.step - offsetZ) > bound + abs(ray.z) * scale else { continue }
        cells[index].low = max(cells[index].low, hit.y - error)
        cells[index].high = min(cells[index].high, hit.y + error)
        cells[index].count += 1
        cells[index].first = min(cells[index].first, d.time)
        cells[index].last = max(cells[index].last, d.time)
      }
    }
    intervals = cells.flatMap { $0.valid ? [$0.low, $0.high] : [.nan, .nan] }
  }

  private func index(_ point: SIMD3<Double>) -> Int? {
    let p = (point - origin) / Self.step
    guard p.x >= 0, p.x < Double(Self.side), p.z >= 0, p.z < Double(Self.side) else { return nil }
    return Int(p.z) * Self.side + Int(p.x)
  }

  func height(at p: SIMD3<Double>) -> Double? {
    guard let i = index(p), cells[i].valid else { return nil }
    return cells[i].value
  }

  func surface(centre: SIMD3<Double>, width: Double, top: Double) -> LandingSurface? {
    let offset = SIMD3(width, 0, width)
    guard let a = index(centre - offset), let b = index(centre + offset) else { return nil }
    var low = Double.infinity, high = -Double.infinity, slope = 0.0, error = 0.0
    var count = Int.max
    let n = Self.side
    for z in (a / n)...(b / n) {
      for x in (a % n)...(b % n) {
        let i = z * n + x
        let c = cells[i]
        guard c.valid else { return nil }
        low = min(low, c.value)
        high = max(high, c.value)
        error = max(error, abs(c.low - centre.y), abs(c.high - centre.y))
        count = min(count, c.count)
        var dx = 0.0, dz = 0.0
        if x > a % n { dx = abs(c.value - cells[i - 1].value) }
        if x < b % n { dx = max(dx, abs(c.value - cells[i + 1].value)) }
        if z > a / n { dz = abs(c.value - cells[i - n].value) }
        if z < b / n { dz = max(dz, abs(c.value - cells[i + n].value)) }
        slope = max(slope, atan(hypot(dx, dz) / Self.step))
      }
    }
    guard high - low + 2 * error <= 0.10, slope <= 0.14 else { return nil }
    return LandingSurface(source: .spin, centre: centre, halfWidth: width, error: error,
      slope: slope, relief: high - low, clearThrough: top, minimumReturns: count)
  }
}
