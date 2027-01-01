import DroneKit
import Foundation

// Compiled ONLY in the test probe and the isolated comparison executable.
// Centre travel ends at 1.32. End caps describe the swept hull at that height.
struct Confirmation: Sendable {
  let pad: SIMD3<Double>
  let side, top: Double
  func encloses(_ a: SIMD3<Double>, _ b: SIMD3<Double>, _ h: SIMD3<Double>) -> Bool {
    LaunchColumn(pad:pad,halfWidth:side,top:top,rise:1.32)?
      .containsClimb(from:a,to:b,half:h) == true
  }
}
