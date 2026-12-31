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

  /// F records receipt, not exposure. Camera delay is 30 ms plus
  /// 25...55 ms radio. FC delay includes the optional 120...320 ms tail.
  /// Subtract the source time intervals before taking the largest skew.
  func pairSkew(motion: Double, fix: Double) -> Double {
    let delta = motion - fix
    return max(abs(delta - latency + 0.055), abs(delta - 0.025 + 0.085))
  }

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
    let delta = residual(other)
    return (delta * delta).sum() <= (growth + radius) * (growth + radius)
  }

  /// Signed distance to the nearest possible transmitted speed, before
  /// propagating either reading in time. A common gain couples the axes.
  func residual(_ other: MotionVector) -> MotionVector {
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
    var best = other - centre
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
      if (delta * delta).sum() < (best * best).sum() { best = delta }
    }
    return best
  }
}

/// Evidence is a short, uninterrupted run outside a packet cell. The
/// projection already allows every in-cell offset, even a slowly changing
/// one. Learning a centre from such readings cannot prove a smaller error.
struct BiasWatch: Sendable {
  private struct Excursion: Sendable {
    var duration = 0.0
    var integral = 0.0
    var previous = 0.0
    var delay = 0.0

    mutating func add(_ x: Double, dt: Double, skew: Double) -> Bool {
      // Opposite signs are separate excursions. Do not charge the first
      // observation for an interval in which the sign was unknown.
      if x * previous <= 0 {
        duration = 0
        integral = 0
        delay = skew
      }
      defer { previous = x }
      guard x != 0, x * previous > 0 else { return false }
      delay = max(delay, skew)
      let old = max(0, duration - delay)
      duration += dt
      // A step seen by one sensor first can account for the entire
      // relative sample delay. Do not integrate that transient.
      let proved = max(0, duration - delay)
      integral += x * (proved - old)
      return proved >= 2
    }
  }

  private var lastMotion = -Double.infinity
  private var lastFix = -Double.infinity
  private var altitude = Excursion()
  private var heading = Excursion()
  private var speed = Array(repeating: Excursion(), count: 3)
  private var failed = false
  private var cleanSince: Double?

  /// Unproved positions cannot earn recovery or bridge two excursions.
  mutating func unproved() -> Bool {
    cleanSince = nil
    altitude = Excursion()
    heading = Excursion()
    speed = Array(repeating: Excursion(), count: 3)
    return !failed
  }

  mutating func accepts(motion: Double, fix: Double, height: Double,
    yaw: Double, velocity: MotionVector?, skew: Double = 0) -> Bool
  {
    guard motion > lastMotion, fix > lastFix else { return !failed }
    let time = min(motion, fix)
    let dt = time - min(lastMotion, lastFix)
    let gap = max(motion - lastMotion, fix - lastFix)
    lastMotion = motion
    lastFix = fix
    if dt.isInfinite { return true }
    let clean = height == 0 && yaw == 0 && (velocity ?? .zero) == .zero
    if gap > 0.5 {
      // Never infer agreement through a hole. A new unexplained
      // discrepancy without continuous evidence requires a fresh proof.
      if !clean { failed = true }
      return unproved()
    }
    if failed {
      guard clean, velocity != nil else { return unproved() }
      let start = cleanSince ?? time
      cleanSince = start
      guard time - start >= 0.5 else { return false }
      failed = false
      return unproved()
    }

    let high = altitude.add(height, dt: dt, skew: skew)
    let turned = heading.add(yaw, dt: dt, skew: skew)
    var drifting = false
    var displacement = MotionVector.zero
    for i in 0..<3 {
      if speed[i].add(velocity?[i] ?? 0, dt: dt, skew: skew) { drifting = true }
      displacement[i] = speed[i].integral
    }
    failed = high || turned || drifting || abs(altitude.integral) >= 0.4
      || abs(heading.integral) >= 0.3 || (displacement * displacement).sum() >= 0.1 * 0.1
    return !failed
  }
}
