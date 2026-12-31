import Foundation

/// FC03/43 quantizes *before* the decoder's yaw rotation. The other terms are
/// assumptions from AircraftReadings and SimulatedDrone, not hardware calibration.
/// Use the largest scale error across scenes. No source clock crosses Telemetry.
struct ReadingBounds: Sendable {
  var latency = 0.040 + 0.015 + 0.22 + 0.10
  var pressure = 0.07 + 0.02
  var speedBias = 0.025 + 0.015
  var scale = 0.09
  var yawBias = (2 + 4 + 0.12) * Double.pi / 180
  var gauge = 1.5 + 0.35
  var halfStep = Observations.linearStep / 2
  var halfAngle = Observations.angleStep / 2
  var halfPercent = 0.5

  var heightError: Double { halfStep + pressure }
  var angleError: Double { halfAngle + yawBias }

  // Target and previous speed are bounded by the same cap. The simulation
  // approaches target in 160 ms. Braking is a LOWER bound, unusable here.
  func speedLimit(_ p: DroneProfile) -> Double { max(0.6, p.speedCap) + p.wind }
  func climbLimit(_ p: DroneProfile) -> Double {
    max(0.6, min(p.speedCap, p.fullStick?.up ?? .infinity)) + p.wind
  }
  func change(_ age: Double, _ p: DroneProfile) -> Double {
    2 * speedLimit(p) * min(1, age / 0.16)
  }

  /// True component = (count * step - residual) / gain. Include both
  /// gain endpoints even when the interval crosses zero or is negative.
  func component(_ x: Double) -> ClosedRange<Double> {
    let e = halfStep + speedBias
    let lo = x - e, hi = x + e
    return (lo / (lo < 0 ? 1 - scale : 1 + scale))...(hi / (hi > 0 ? 1 - scale : 1 + scale))
  }
}

typealias MotionVector = SIMD3<Double>

/// Coordinates match the FC grid, expressed as right/up/back at zero yaw.
extension SIMD3 where Scalar == Double {
  func yawed(_ theta: Double) -> Self {
    let c = cos(theta), s = sin(theta)
    return Self(c*x - s*z, y, s*x + c*z)
  }
}

/// A box in the original grid plus a ball of possible change since sampling.
/// Distance to the box uses the nearest point on each axis, never a diagonal
/// half-width added to every component.
struct PacketSpeed {
  let centre: MotionVector
  let lo, hi: MotionVector
  let growth: Double
  private let halfWidth: Double
  private let scale: Double

  init(_ velocity: MotionVector, yaw: Double, bounds: ReadingBounds, growth: Double) {
    centre = velocity.yawed(yaw)
    let x = bounds.component(centre.x), y = bounds.component(centre.y), z = bounds.component(centre.z)
    lo = [x.lowerBound, y.lowerBound, z.lowerBound]
    hi = [x.upperBound, y.upperBound, z.upperBound]
    self.growth = growth
    halfWidth = bounds.halfStep + bounds.speedBias
    scale = bounds.scale
  }

  func horizontalError(angle: Double) -> Double {
    let e = pointwiseMax(centre - lo, hi - centre)
    return hypot(e.x, e.z) + growth + 2 * hypot(centre.x, centre.z) * sin(angle / 2)
  }

  func overlaps(_ other: MotionVector, radius: Double) -> Bool {
    // One gain for the entire packet. At reciprocal gain g, the nearest
    // point is the projection onto g * [lower, upper]. Its squared distance
    // is quadratic between successive face crossings.
    let lower = centre - MotionVector(repeating: halfWidth)
    let upper = centre + MotionVector(repeating: halfWidth)
    let left = 1 / (1 + scale), right = 1 / (1 - scale)
    var cuts = [left, right]
    for i in 0..<3 {
      for face in [lower[i], upper[i]] where face != 0 {
        let g = other[i] / face
        if g > left && g < right { cuts.append(g) }
      }
    }
    cuts.sort()
    for (a, b) in zip(cuts, cuts.dropFirst()) {
      let mid = (a + b) / 2
      var slope = MotionVector.zero
      for i in 0..<3 {
        if other[i] < lower[i] * mid { slope[i] = lower[i] }
        if other[i] > upper[i] * mid { slope[i] = upper[i] }
      }
      let norm = (slope * slope).sum()
      let g = norm == 0 ? mid : max(a, min(b, (other * slope).sum() / norm))
      let delta = other - other.clamped(lowerBound: lower * g, upperBound: upper * g)
      if (delta * delta).sum() <= (growth + radius) * (growth + radius) { return true }
    }
    return false
  }
}

/// Time integrals of signed centre residuals. This is a separate consistency
/// alarm, NOT a claim that repeated rounding errors are independent. Even
/// honest constant sub-bin offsets can eventually require a stop.
struct BiasWatch: Sendable {
  private var lastMotion = -Double.infinity
  private var lastFix = -Double.infinity
  private var altitude = 0.0
  private var heading = 0.0
  private var displacement = MotionVector.zero
  private var failed = false

  mutating func accepts(motion: Double, fix: Double, height: Double,
    yaw: Double, velocity: MotionVector?) -> Bool
  {
    guard !failed else { return false }
    guard motion > lastMotion, fix > lastFix else { return true }
    let dt = min(motion, fix) - min(lastMotion, lastFix)
    let gap = max(motion - lastMotion, fix - lastFix)
    lastMotion = motion
    lastFix = fix
    guard gap <= 0.5 else { return true }
    altitude += height * dt
    heading += yaw * dt
    if let velocity { displacement += velocity * dt }
    // One guard timeout (2 s) of the previous disagreement budgets, or
    // 10 cm of unaccounted travel. Never reset this on a witness rebase.
    failed = abs(altitude) >= 0.2 * 2 || abs(heading) >= 0.15 * 2
      || (displacement * displacement).sum() >= 0.1 * 0.1
    return !failed
  }
}
