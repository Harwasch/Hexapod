import Foundation

/// A radial velocity allowance at exposure. Treat disagreement and delay
/// as shared dynamics errors. Repeated pixels cannot average either down.
struct SpeedCheck {
  private var last: (time: Double, speed: SIMD3<Double>)?
  private var consecutive = 0
  private var peak = 0.0
  private func norm(_ v: SIMD3<Double>) -> Double { sqrt((v * v).sum()) }

  private struct Sample {
    let t: Double
    let p, v: SIMD3<Double>
  }
  private var recent = [Sample]()
  private var spread = 0.0

  // Estimate sensor bias on a chord, not present speed on a chord.
  // The last packet carries the change since the mean of the window.
  // A draught, a lost image or a change of reference invalidates the fit.
  mutating func current(
    time: Double, position: SIMD3<Double>, packet: SIMD3<Double>?,
    fused: SIMD3<Double>?, fixed: Bool, lead: Double
  ) -> SIMD3<Double>? {
    spread = 0
    guard fixed, let packet, let fused, norm(packet) < 0.7, abs(lead) < 0.15,
      norm(fused - packet) < 0.065
    else {
      recent.removeAll(keepingCapacity: true)
      return fused
    }
    if let end = recent.last,
      !(0.02...0.15).contains(time - end.t) || norm(packet - end.v) > 0.055
    {
      recent.removeAll(keepingCapacity: true)
    }
    recent.append(Sample(t: time, p: position, v: packet))
    while recent.count > 16 || time - recent[0].t > 0.65 { recent.removeFirst() }
    let first = recent[0]
    let length = time - first.t
    guard length >= 0.39 else { return fused }
    var integral = SIMD3<Double>.zero
    for (a, b) in zip(recent, recent.dropFirst()) {
      integral += (a.v + b.v) * ((b.t - a.t) / 2)
      spread = max(spread, norm(b.v - packet), norm(a.v - packet))
    }
    let bias = (position - first.p - integral) / length
    guard spread < 0.06, norm(bias) < 0.06 else {
      recent.removeAll(keepingCapacity: true)
      return fused
    }
    // Chord uncertainty is shared by adjacent intervals. Shrink
    // toward the packet using the 20 mm two-endpoint noise model.
    let gain = 1 / (1 + pow(0.02 / (length * 0.03), 2))
    return packet + bias * gain
  }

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
    let gain = max(norm(packet), speed) * max(noise?.scale ?? 0, 0.09)
    let disagreement = max(norm(fused - optical), norm(fused - packet))
    let dynamics = peak * (abs(lead) + clock.sigma)
    // A step at the end of a steady window may have no preceding
    // acceleration signature. Reserve its full possible response in
    // the unobserved part of the interval. The fastest stress plant
    // has a 120 ms time constant. The simulated disturbance is a
    // (0.34, 0, -0.12) m/s target step.
    let hidden = abs(lead) + 3 * clock.sigma
    let edge = hypot(0.34, 0.12) * (1 - exp(-hidden / 0.12))
    // A zero code may be a persistent drift. Three axes each
    // contribute half a bin, slow bias and read noise. A chord can
    // locate the mean within a bin but cannot prove the final sample.
    let packetRadius = sqrt(3) * (0.05 + 0.025 + 0.015)
    let radial = edge + norm(fused - packet) + max(packetRadius, 3 * sensor) + gain
    let observed = hypot(sensor + gain, hypot(disagreement, dynamics))
    return max(hypot(observed, edge / 3), radial / 3, spread / 3)
  }
}
