import Foundation

/// SI. The wind is a change relative to the air already balanced by the
/// aircraft. The initial drift therefore enters the initial condition once.
package enum Draught {
  package static let hold = 0.15          // three 20 Hz commands
  package static let reaction = hold + 0.10 // assumed dispatch and delivery
  package static let nominal = 1.0       // assumed s⁻¹, not measured on a Neo 2
  package static let upper = 3.0         // stress envelope, s⁻¹
  package static let airSpeed = 0.45      // assumed m/s on either side of an opening
  package static let reversal = 2 * airSpeed

  /// Integrate constant air and control acceleration over one interval.
  /// dv/dt = k*(wind - v) + control. Available to the simulated plant.
  package static func change(speed: Double, wind: Double, k: Double,
    control: Double, dt: Double) -> (speed: Double, distance: Double) {
    let a = k * (wind - speed) + control
    let x = k * dt
    if x < 1e-5 {
      let dv = a * dt * (1 - x / 2 + x * x / 6)
      let dx = a * dt * dt * (0.5 - x / 6 + x * x / 24)
      return (speed + dv, speed * dt + dx)
    }
    let response = -expm1(-x) / k
    return (speed + a * response, speed * dt + a * (dt - response) / k)
  }

  /// Upper bound on movement toward a limiting face. Supremum over k
  /// in [0,kMax] and arbitrary gust edges, including a reversal. Drop
  /// beneficial damping, so even an edge that arrives late is covered.
  /// The brake must be able to hold zero against the continuing push.
  static func reserve(drift: Double, error: Double, reaction: Double, brake: Double,
    kMax: Double = upper, windChange: Double = reversal, residual: Double = 0) -> Double {
    // This component is external to the station keeper. Even an ideal
    // stop of the commanded motion cannot terminate it. Its integral
    // over an unbounded hover is infinite for any positive speed.
    guard residual == 0 else { return .infinity }
    guard [drift, error, reaction, brake, kMax, windChange].allSatisfy({ $0.isFinite && $0 >= 0 })
    else { return .infinity }
    let push = kMax * windChange
    let remaining = brake - push
    guard remaining > 0 else { return .infinity }
    let initial = drift + error
    let after = initial + push * reaction
    return initial * reaction + 0.5 * push * reaction * reaction
      + after * after / (2 * remaining)
  }
}

/// A change in either measured velocity can invalidate the room estimate.
/// Never infer a smaller gust from agreement, a repeated sample or silence.
struct PushMonitor: Sendable {
  private struct Sample: Sendable {
    let v: SIMD3<Double>
    let time: Double
  }
  private var camera, controller: Sample?
  private(set) var exceeded = false

  mutating func interrupt() {
    camera = nil
    controller = nil
  }

  mutating func observe(visual: SIMD3<Double>?, poseTime: Double,
    fc: SIMD3<Double>?, motionTime: Double) {
    func next(_ old: Sample?, _ velocity: SIMD3<Double>?, _ time: Double) -> (Sample?, Bool) {
      guard let v = velocity, time.isFinite, (v * v).sum().isFinite else { return (old, false) }
      let horizontal = SIMD3(v.x, 0, v.z)
      let sample = Sample(v: horizontal, time: time)
      let sustained = hypot(v.x, v.z) > Draught.airSpeed
      guard let old else { return (sample, sustained) }
      let dt = time - old.time
      guard dt > 0 else { return (old, false) }
      // Conservative trigger. Commanded acceleration can also trip it.
      let change = horizontal - old.v
      let acceleration = sqrt((change * change).sum()) / dt
      // From a = k(U - v), the initial velocity plus the mean change
      // rate / k is already enough to flag some partially damped jets.
      // This finite difference is a veto, never a certificate of calm.
      let inferred = old.v + change / (dt * Draught.nominal)
      let excess = sustained || acceleration > Draught.nominal * Draught.airSpeed
      return (sample, excess || hypot(inferred.x, inferred.z) > Draught.airSpeed)
    }
    let v = next(camera, visual, poseTime)
    let c = next(controller, fc, motionTime)
    camera = v.0
    controller = c.0
    exceeded = exceeded || v.1 || c.1
  }
}

/// Map evidence can identify additional openings (including very wide ones).
/// This is a veto only. It cannot clear the guard's geometric test.
public protocol DraughtSpace: FreeSpace {
  func crossesOpening(from: SIMD3<Double>, to: SIMD3<Double>, halfExtents: SIMD3<Double>) -> Bool
}

extension Draught {
  /// A metre of extra horizontal air around the entire stop, as used for
  /// the room survey. Unknown and solid both count as possible jambs.
  /// This is a proximity test, not evidence of still air in an open space.
  static func exposed(in space: any FreeSpace, at p: SIMD3<Double>,
    along u: SIMD3<Double>, distance: Double, sweep: SIMD3<Double>,
    held: SIMD3<Double>) -> Bool {
    if let map = space as? any DraughtSpace,
      map.crossesOpening(from: p, to: p + u * distance, halfExtents: held) { return true }
    return space.freeTravel(from: p, along: u,
      halfExtents: sweep + SIMD3(1, 0, 1), limit: distance) != distance
  }
}
