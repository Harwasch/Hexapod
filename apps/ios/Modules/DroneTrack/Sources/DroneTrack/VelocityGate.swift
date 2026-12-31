import DroneKit
import Foundation

/// Compare speeds in world axes before the packet can move a search
/// centre. A sustained contradiction latches until three independent
/// camera derivatives agree. Missing samples do not clear a fault.
struct VelocityGate {
  private var fault = false
  private var agreeing = 0

  static func world(_ v: SIMD3<Double>, _ q: SIMD4<Double>) -> SIMD3<Double> {
    let u = SIMD3(q.x, q.y, q.z)
    func cross(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> SIMD3<Double> {
      SIMD3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x)
    }
    return v + cross(u, v * q.w + cross(u, v)) * 2
  }

  func permits(_ v: SIMD3<Double>, previous: PoseEstimate?, time: Double) -> Bool {
    guard !fault, (v * v).sum() <= 9 else { return false }
    guard let p = previous, p.source == .camera, let body = p.body,
      let speed = p.velocity, (0...0.24).contains(time - p.time)
    else { return true }
    let d = Self.world(v, body.rotation) - speed
    return (d * d).sum() < 0.04
  }

  mutating func observe(_ v: SIMD3<Double>, optical: SIMD3<Double>?, fixed: Bool) -> Bool {
    guard let optical else { return !fault }
    let d = v - optical
    if (d * d).sum() >= 0.04 {
      agreeing = 0
      fault = true
    } else if fault {
      agreeing = fixed && (d * d).sum() < 0.01 ? agreeing + 1 : 0
      if agreeing >= 3 { fault = false }
    }
    return !fault
  }
}
