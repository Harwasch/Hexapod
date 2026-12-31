import Foundation

/// A radial velocity allowance at exposure. Treat disagreement and delay
/// as shared dynamics errors. Repeated pixels cannot average either down.
struct SpeedCheck {
  private var last: (time: Double, speed: SIMD3<Double>)?
  private var consecutive = 0
  private var peak = 0.0
  private func norm(_ v: SIMD3<Double>) -> Double { sqrt((v * v).sum()) }

  mutating func sigma(
    time: Double, packet: SIMD3<Double>?, optical: SIMD3<Double>?,
    fused: SIMD3<Double>?, precise: Bool, noise: MotionNoise?,
    lead: Double, clock: ExposureClock, envelope: Double = 3.5
  ) -> Double {
    guard let packet, let optical, let fused else {
      self = SpeedCheck()
      // No derivative on first lock. Missing motion reports, a dropout
      // or a restart must not imply precise hover to the swept guard.
      return optical == nil ? envelope / 3 : (0.75 + norm(optical ?? .zero)) / 3
    }
    let residual = norm(packet - optical)
    defer { last = (time, packet) }
    guard let last, (0.02...0.15).contains(time - last.time) else {
      peak = 0
      consecutive = 0
      return max(0.25, residual)
    }
    let acceleration = norm(packet - last.speed) / (time - last.time)
    peak = max(peak * 0.7, acceleration)
    let agree = precise && residual < 0.065 && peak < 0.3 && abs(lead) < 0.15
    consecutive = agree ? min(4, consecutive + 1) : 0
    // The two velocity estimates share packet information. Enclose
    // both and retain resolution, bias, gain and timing allowances
    // even on a steady, repeatedly anchored traverse.
    let speed = norm(fused)
    let floor = consecutive == 4 ? 0.03 : 0.08
    let sensor = max(noise?.speed ?? 0, floor) + (noise?.bias ?? 0.005)
    let gain = speed * (noise?.scale ?? 0.026)
    let disagreement = max(norm(fused - optical), norm(fused - packet))
    let dynamics = peak * (abs(lead) + clock.sigma)
    return hypot(sensor + gain, hypot(disagreement, dynamics))
  }
}
