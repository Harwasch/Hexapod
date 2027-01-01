import Foundation

// Compiled ONLY in the test probe and the isolated comparison executable.
// Centre travel ends at 1.32. End caps describe the swept hull at that height.
struct Confirmation: Sendable {
  let pad: SIMD3<Double>
  let side, top: Double
  func encloses(_ a: SIMD3<Double>, _ b: SIMD3<Double>, _ h: SIMD3<Double>) -> Bool {
    guard h.min() >= 0, side.isFinite, top.isFinite, side > 0, top > 0 else { return false }
    for v in [a - pad, b - pad] {
      guard abs(v.x) + h.x <= side, abs(v.z) + h.z <= side, v.y + h.y <= top, v.y <= 1.32 else {
        return false
      }
    }
    return true
  }
}
