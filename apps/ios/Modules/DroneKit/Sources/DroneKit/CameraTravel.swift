import Foundation

/// Compare horizontal camera displacement with the integral of the camera's
/// own world velocity. Agreement with a rounded FC count cannot prove this.
/// A two-second window keeps a small in-bin offset from accumulating forever.
struct CameraTravel: Sendable {
  private struct Sample: Sendable {
    let time, radius: Double
    let position, speed, integral: SIMD2<Double>
  }
  private var samples = [Sample]()
  private var consistent = true
  private(set) var proved = false

  mutating func check(_ pose: PoseEstimate) -> Bool {
    guard pose.source == .camera, let p = pose.body?.position, let v = pose.velocity else {
      samples.removeAll()
      proved = false
      return consistent
    }
    let speed = SIMD2(v.x, v.z)
    let position = SIMD2(p.x, p.z)
    var integral = SIMD2<Double>.zero
    if let last = samples.last {
      let dt = pose.time - last.time
      guard dt > 0 else { return consistent }
      if dt >= 2 { samples.removeAll() }
      else { integral = last.integral + (speed + last.speed) * (dt / 2) }
    }
    proved = false
    let radius = pose.positionBound(age: 0)
    samples.append(Sample(time: pose.time, radius: radius,
      position: position, speed: speed, integral: integral))
    // Keep the last sample at or before the window boundary. Never
    // give duplicate photos time credit. Bound storage on hostile clocks.
    while samples.count > 1 && samples[1].time <= pose.time - 2 {
      samples.removeFirst()
    }
    if samples.count > 64 {
      samples.removeFirst()
      consistent = false
      return false
    }
    let first = samples[0]
    guard pose.time - first.time >= 2 else { return consistent }
    let error = position - first.position - (integral - first.integral)
    consistent = hypot(error.x, error.y) <= max(0.1, radius + first.radius)
    proved = consistent
    return consistent
  }
}
