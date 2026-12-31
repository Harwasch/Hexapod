import DroneKit
import Foundation

enum PadView {
  static let pitch = -50 * Double.pi / 180

  // Look along the final approach, not along a previous survey bearing.
  // Leave the last few centimetres alone to avoid chasing position noise.
  static func approach(_ request: FlightWish, body: Pose, home: Point) -> FlightWish {
    var result = request
    result.gimbalPitch = pitch
    guard request.phase == .goHome else { return result }
    let d = home - body.position
    let delta = wrapped(atan2(d.x, -d.z) - body.yaw)
    if hypot(d.x, d.z) > 0.45 && abs(delta) > 0.17 {
      result.velocity = .zero
      result.turn = min(0.35, max(-0.35, delta))
    } else {
      result.turn = 0
      if result.velocity.length > 0.23 {
        result.velocity *= 0.23 / result.velocity.length
      }
    }
    return result
  }
}
