import Foundation

public extension DroneProfile {
  /// DJI Neo 2 with guards and digital transceiver, 167 L × 171 W × 54 H mm.
  /// Assumed installation tolerance per face. Verify about the actual tracked origin.
  static let neo2HalfExtents = SIMD3<Double>(0.0855, 0.027, 0.0835) + SIMD3(repeating: 0.005)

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
}
