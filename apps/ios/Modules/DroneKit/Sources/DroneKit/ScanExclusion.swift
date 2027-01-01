import Foundation

/// Confirmed and unanswered marks close space. Rejection of a suggestion
/// grants no clearance. A strip conservatively includes its enclosing box.
public struct ScanExclusion: Hashable, Sendable, Codable {
  public let low, high: SIMD3<Double>
  public init(low: SIMD3<Double>, high: SIMD3<Double>) {
    self.low = low
    self.high = high
  }
  public static func strip(
    from a: SIMD2<Double>, to b: SIMD2<Double>, floor: Double, ceiling: Double, error: Double
  ) -> Self {
    guard error >= 0, error.isFinite, floor <= ceiling,
      a.x.isFinite, a.y.isFinite, b.x.isFinite, b.y.isFinite
    else {
      return Self(low: .init(repeating: .nan), high: .zero)
    }
    return Self(
      low: [min(a.x, b.x) - error, floor, min(a.y, b.y) - error],
      high: [max(a.x, b.x) + error, ceiling, max(a.y, b.y) + error])
  }

  /// Error bounds lateral displacement on each ray including tap angle at
  /// its farthest plausible range. Unknown error or parallel rays need a strip.
  public static func taps(
    from a: SIMD3<Double>, ray u: SIMD3<Double>, other b: SIMD3<Double>,
    direction v: SIMD3<Double>, error: Double
  ) -> Self? {
    guard error >= 0, error.isFinite else { return nil }
    let x = u / sqrt((u * u).sum())
    let y = v / sqrt((v * v).sum())
    let c = (x * y).sum()
    let d = b - a
    let sine = sqrt(1 - c * c)
    guard sine > 0 else { return nil }
    let s = ((x * d).sum() - c * (y * d).sum()) / (sine * sine)
    let t = c * s - (y * d).sum()
    let p = a + s * x
    let delta = p - (b + t * y)
    let gap = sqrt((delta * delta).sum())
    guard s > 0, t > 0, gap <= 2 * error else { return nil }
    let r = error + (2 * error + gap) / sine
    guard r.isFinite, r < s, r < t else { return nil }
    return Self(low: p - r, high: p + r)
  }
}
