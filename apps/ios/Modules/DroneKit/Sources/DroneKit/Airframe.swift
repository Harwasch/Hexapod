import Foundation

public extension DroneProfile {
  /// DJI Neo 2 with guards and digital transceiver, 167 L × 171 W × 54 H mm.
  /// Assumed installation tolerance per face. Verify about the actual tracked origin.
  static let neo2Width = 0.171
  static let neo2HalfExtents = SIMD3<Double>(neo2Width / 2, 0.027, 0.0835) + SIMD3(repeating: 0.005)

  /// Level support over a continuous yaw interval, also used by simulated contact detection.
  func yawEnvelope(heading: Double, uncertainty: Double) -> SIMD3<Double> {
    let h = halfExtents
    let r = hypot(h.x, h.z)
    guard heading.isFinite, abs(heading) <= 1e6, uncertainty >= 0, uncertainty < .pi / 4
    else { return [r, h.y, r] }
    // Fold into the first quadrant. Each projection peaks at its diagonal.
    // Reflection at a quadrant boundary cannot move the peak closer.
    let a = atan2(abs(sin(heading)), abs(cos(heading)))
    func support(_ x: Double, _ z: Double) -> Double {
      r * cos(max(0, abs(a - atan2(z, x)) - uncertainty))
    }
    return [support(h.x, h.z), h.y, support(h.z, h.x)]
  }

  // A change of wish cannot reset the yaw in the filters. Use the
  // same interval for the hull and the commanded direction.
  static func headingError(age: Double, rate: Double) -> Double {
    0.15 + rate * (PoseEstimate.captureLag + age + 0.10 + 0.25 + 0.075 + 0.12)
  }

  func sweptBody(heading: Double?, age: Double, rate: Double, tilt: Double) -> SIMD3<Double> {
    let h = halfExtents
    let radius = hypot(h.x, h.z)
    let corner = hypot(radius, h.y)
    let sphere = SIMD3<Double>(repeating: corner)
    // Other simulated hulls keep their original full-yaw envelope at
    // measured tilt. They do not share the Neo 2 installation or dynamics.
    if simulated, h != Self.neo2HalfExtents, tilt.isFinite {
      let sine = abs(sin(tilt))
      let width = radius + h.y * sine
      return [width, h.y + radius * sine, width]
    }
    // Hardware keeps the entire 3D corner until its attitude is bounded.
    guard simulated, model == "Simulated", h == Self.neo2HalfExtents,
      tilt.isFinite, tilt >= 0, tilt < .pi / 2, rate >= 0, age >= 0 else { return sphere }
    // Assumed 0.15 rad heading bound. Charge receipt lag, decision age, delivery
    // and neutral, plus the integrated tails of BOTH simulated yaw filters.
    // The maximum rate includes every previous command in this sortie.
    let angle = Self.headingError(age: age, rate: rate)
    let level = yawEnvelope(heading: heading ?? .nan, uncertainty: angle)
    // Simulated body stays level. Additionally stress an assumed 0.20 rad
    // tilt about any horizontal axis during gusts and braking. Horizontal
    // contraction can increase a single component by r*(1-cos(tilt)).
    let a = min(Double.pi / 2, tilt + 0.20)
    let pad = radius * (1 - cos(a)) + h.y * sin(a)
    return [min(corner, level.x + pad), min(corner, h.y + radius * sin(a)),
      min(corner, level.z + pad)]
  }
}
