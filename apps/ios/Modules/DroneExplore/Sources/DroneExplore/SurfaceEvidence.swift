import DroneKit
import Foundation

/// Positive endpoints only. No plane extrapolation across holes or doorways.
/// A missing reference always costs the refinement, never the obstruction.
struct SurfaceEvidence: Sendable {
  private struct Sample: Sendable {
    let point: Point
    let error: Double
  }

  private var samples = [Key: Sample]()

  mutating func hit(_ point: Point, error: Double) {
    guard error < Key.size else { return }
    let key = Key(point)
    if error < (samples[key]?.error ?? .infinity) {
      samples[key] = Sample(point: point, error: error)
    }
  }

  func point(at key: Key) -> Point? { samples[key]?.point }
  var measuredPoints: [Point] { samples.keys.sorted().compactMap { samples[$0]?.point } }

  mutating func remove(_ key: Key) {
    if samples[key] != nil { samples[key] = nil }
  }

  /// Fit one scale to the picture, with one vote per distinct reference.
  /// It can veto a match, never correct a distance or shrink its error.
  func match(_ view: DepthView, volume: Volume) -> Set<Int> {
    guard !samples.isEmpty, view.width * view.height <= 12000,
      let bound = view.positionBound, bound < Key.size
    else { return [] }
    let w = view.width, h = view.height, p = view.camera.position, lens = view.lens
    var matches = [(index: Int, distance: Double, known: Double)]()
    var ratios = [Double]()
    var used = Set<Key>()
    var sectors = Set<Int>()
    var returns = 0
    for (i, value) in view.metres.enumerated() where value > 0 && value <= 12 {
      let x = i % w, y = i / w
      let a = ((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx
      let b = ((Double(y) + 0.5) / Double(h) - lens.cy) / lens.fy
      let ray = view.camera.rotate([a, -b, -1])
      let d = ray.length * Double(value)
      guard d <= 12 else { continue }
      returns += 1
      let unit = ray / ray.length
      let error = d * 2 * view.relativeError + bound
      var t = 0.0
      while t < d + error {
        let k = Key(p + unit * t)
        t += Key.size / 2
        guard let sample = samples[k], volume.state(k) == .solid else { continue }
        let v = sample.point - p
        let s = (v * unit).sum()
        guard s > 0, (v - unit * s).length <= Key.size / 2 else { continue }
        if sample.error < error, abs(s - d) <= error {
          matches.append((i, d, s))
          if used.insert(k).inserted {
            ratios.append(d / s)
            sectors.insert((2 * x / w) + 2 * (2 * y / h))
          }
        }
        break
      }
    }
    guard ratios.count >= 12, sectors.count >= 3, matches.count * 2 > returns else { return [] }
    ratios.sort()
    let scale = ratios[ratios.count / 2]
    let residual = ratios.map { abs($0 - scale) }.sorted()
    guard abs(scale - 1) <= view.relativeError, residual[ratios.count / 2] <= 0.04 else {
      return []
    }
    var accepted = Set<Int>()
    for m in matches where abs(m.distance - scale * m.known) < Key.size / 2 {
      accepted.insert(m.index)
    }
    return accepted.count * 2 > returns ? accepted : []
  }
}

/// One conservative plane through a mixed voxel. Offsets are relative to
/// the voxel centre. The closed side includes the full original band.
struct BandFront: Sendable, Codable {
  let normal: Point
  let offset: Double

  init(normal: Point, offset: Double) {
    self.normal = normal
    self.offset = offset
  }

  /// Over the cube, the worst change in projection is half a side times
  /// the L1 difference of normals. This merge can only add closed space.
  func including(_ other: Self) -> Self {
    let change = (normal - other.normal).absoluteSum * (Key.size / 2)
    return Self(normal: normal, offset: min(offset, other.offset - change))
  }

  func clears(_ key: Key, from a: Point, to b: Point, half: Point) -> Bool {
    let support = (half * normal).absoluteSum
    let start = ((a - key.centre) * normal).sum()
    let end = ((b - key.centre) * normal).sum()
    return max(start, end) + support + 1e-8 < offset
  }
}

private extension Point {
  var absoluteSum: Double { abs(x) + abs(y) + abs(z) }
}
