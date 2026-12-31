import Foundation

/// Offset between speed and image sampling for equal receipt stamps.
/// Positive means the speed channel leads the picture. All values in seconds.
/// This estimates relative timing only. Absolute link latency is unobservable.
struct ExposureClock {
  private typealias V = SIMD3<Double>
  private struct Endpoint {
    let time: Double
    let position, speed: V
    let age: Double
  }
  private var start: Endpoint?
  private var last: Endpoint?
  private var integral = V.zero
  private var stamp: Double?
  private(set) var offset = 0.0

  // Engineering priors pending a per-unit bench measurement. An
  // unobserved offset has 110 ms RMS. Packet jitter (25 ms RMS) does
  // not average away on the next exposure. Age out stale excitation.
  private var variance = 0.11 * 0.11
  var sigma: Double { sqrt(variance + 0.025 * 0.025) }

  mutating func advance(to t: Double) {
    defer { stamp = t }
    guard let stamp, (0...2).contains(t - stamp) else {
      self = ExposureClock()
      return
    }
    variance = min(0.11 * 0.11, variance + 0.0001 * (t - stamp))
  }

  mutating func observe(
    time: Double, position: SIMD3<Double>, speed: SIMD3<Double>, age: Double, fixed: Bool
  ) {
    guard fixed, (0...0.15).contains(age), (speed * speed).sum() < 5.29,
      (position * position).sum() < 1e8, time == stamp
    else {
      start = nil
      last = nil
      return
    }
    let end = Endpoint(time: time, position: position, speed: speed, age: age)
    defer { last = end }
    guard let first = start, let previous = last,
      (0.001...0.24).contains(time - previous.time),
      (0.001...0.24).contains(time - age - previous.time + previous.age)
    else {
      start = end
      integral = .zero
      return
    }
    let dt = time - age - previous.time + previous.age
    integral += (previous.speed + speed) * (dt * 0.5)
    let duration = time - first.time
    guard duration >= 0.39 else { return }
    defer {
      start = end
      integral = .zero
    }
    // Integral between packet stamps minus the visual chord is,
    // to first order, offset times the change in endpoint velocities.
    // Include the exact receipt ages before projecting on that column.
    let change = speed - first.speed
    let energy = (change * change).sum()
    guard energy > 0.0256 else { return }
    let residual = integral + speed * age - first.speed * first.age - (position - first.position)
    let observation = (change * residual).sum() / energy
    guard abs(observation) <= 0.32 else { return }
    let orthogonal = residual - change * observation
    // Keep a 20 mm chord floor (two metric resections, gain/bias and
    // trapezoidal integration). Shared endpoints preclude treating
    // overlapping differences as independent clock measurements.
    let noise = (0.0004 + (orthogonal * orthogonal).sum()) / energy
    let innovation = observation - offset
    let gain = min(0.65, variance / (variance + noise))
    offset += gain * innovation
    variance = min(
      0.0121,
      max(0.0009, (1 - gain) * variance + gain * max(0, innovation * innovation - noise - variance))
    )
  }
}
