import Foundation

/// Velocity at the latest exposure. Each chord defines a ball containing
/// the endpoint velocity, conditional on the stated acceleration, timing
/// and differential registration envelopes. Overlapping chords share the
/// endpoint. Never divide their uncertainty by the number of pictures.
struct VisualSpeed {
  typealias V = SIMD3<Double>
  struct Estimate {
    var velocity: V
    var radius: Double
  }
  private struct Sample {
    let time: Double
    let p: V
    let residual: Double
  }
  private var history = [Sample]()
  private func length(_ v: V) -> Double { sqrt((v * v).sum()) }

  mutating func measure(
    time: Double, position: V, optical: V?, packet: V?,
    fixed: Bool, differential: Double
  ) -> Estimate? {
    guard fixed, let optical, length(optical) < 0.5,
      (0...0.025).contains(differential), time.isFinite, length(position).isFinite
    else {
      history.removeAll(keepingCapacity: true)
      return nil
    }
    if let end = history.last, !(0.06...0.14).contains(time - end.time) {
      history.removeAll(keepingCapacity: true)
    }
    history.append(Sample(time: time, p: position, residual: differential))
    while history.count > 10 || time - history[0].time > 0.64 { history.removeFirst() }
    guard history.count >= 5, time - history[0].time >= 0.36 else { return nil }

    // Cancel only a constant frame translation. The shared 4.5% scale
    // acts on displacement. Allow 10 mm at EACH endpoint even for
    // noiseless matches. Add measured differential registration noise.
    // Assume up to 3.2 m/s² on slow passes (the 0.36 m/s gust with
    // 120 ms response starts at 3.01 m/s²), 30 ms differential receipt
    // jitter (F's 25–55 ms radio). A constant unknown delay cancels.
    let jitter = 0.030
    let acceleration = 3.2
    var constraints = [Estimate]()
    var weighted = V.zero
    var total = 0.0
    for h in history.dropLast() {
      let dt = time - h.time
      let displacement = position - h.p
      let chord = displacement / dt
      let distanceError =
        max(0.010, h.residual) + max(0.010, differential)
        + 0.045 * length(displacement) + jitter * length(chord)
      // For any admissible exposure interval T, integrating |a| <= A
      // bounds |v_now - v_mean| by A*T/2. The total is convex in T,
      // so the larger of the two endpoint costs covers the interval.
      func cost(_ t: Double) -> Double { distanceError / t + acceleration * t / 2 }
      let radius = max(cost(dt - jitter), cost(dt + jitter))
      guard length(chord) < 0.5, length(chord - optical) <= radius else {
        history.removeAll(keepingCapacity: true)
        return nil
      }
      // Fit displacement against time through the latest position.
      // Give the recent end more influence on a changing velocity.
      let weight = dt * dt * exp(-dt / 0.10)
      weighted += chord * weight
      total += weight
      constraints.append(.init(velocity: chord, radius: radius))
    }
    let velocity = weighted / total
    // A ball about the fitted derivative enclosing any one constraint
    // also encloses their intersection, even with perfect correlation.
    var radius = Double.infinity
    for c in constraints {
      let difference = length(c.velocity - velocity)
      guard difference <= c.radius else {
        history.removeAll(keepingCapacity: true)
        return nil
      }
      radius = min(radius, c.radius + difference)
    }
    // The packet can veto a steady-motion fit. It cannot tighten it.
    if let packet, length(packet - velocity) > 0.16 {
      history.removeAll(keepingCapacity: true)
      return nil
    }
    return .init(velocity: velocity, radius: radius)
  }
}
