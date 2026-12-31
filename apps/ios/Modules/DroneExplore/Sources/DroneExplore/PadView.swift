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

extension PadView {
  /// Projection is for view selection only. A fitting square says nothing
  /// about occupancy. Only FlightGuard accepts an actual registered picture.
  static func contains(camera: Pose, lens: Lens, centre: Point, radius: Double, error: Double) -> Bool {
    guard camera.sane, centre.sane, lens.calibrated, lens.fx > 0, lens.fy > 0,
      radius.isFinite, radius > 0, error.isFinite, error >= 0 else { return false }
    var inverse = camera
    let q = camera.rotation
    inverse.rotation = [-q.x, -q.y, -q.z, q.w]
    for x in [-radius, radius] {
      for y in [-error, error] {
        for z in [-radius, radius] {
          let d = inverse.rotate(centre + Point(x,y,z) - camera.position)
          guard d.z < 0, (0..<1).contains(lens.cx - lens.fx * d.x / d.z),
            (0..<1).contains(lens.cy + lens.fy * d.y / d.z) else { return false }
        }
      }
    }
    return true
  }

  /// Predict the frame at the mechanical stop from the measured optical
  /// centre and heading. Never pass this prediction to the guard as proof.
  static func possible(camera: Pose, profile: DroneProfile, centre: Point, radius: Double,
    error: Double) -> Bool {
    let a = profile.gimbalRange.lowerBound / 2
    let h = camera.yaw / 2
    var predicted = camera
    predicted.rotation = [sin(a)*cos(h), -cos(a)*sin(h), sin(a)*sin(h), cos(a)*cos(h)]
    return contains(camera: predicted, lens: profile.lens, centre: centre, radius: radius, error: error)
  }
}

/// A single request to the guard, not a descent latch. The guard limits
/// the steep exposure to one second, including slew. Never renew it by
/// pulsing LAND. A cancelled attempt needs a new approach.
struct FinalLook {
  private(set) var active = false
  private var cancelled = false
  private var last = -Double.infinity

  mutating func cancel() {
    if active { cancelled = true }
    active = false
  }

  mutating func ask(at now: Double, height: Double, aligned: Bool, possible: Bool, pitch: Double)
    -> Bool
  {
    guard !cancelled, now.isFinite, now >= last, (1.25...1.5).contains(height), aligned,
      pitch.isFinite, pitch >= -Double.pi / 2, pitch <= -Double.pi / 4
    else { cancel(); return false }
    if active {
      guard now - last <= 0.5 else { cancel(); return false }
    } else {
      guard possible, pitch >= -55 * Double.pi / 180 else { return false }
      active = true
    }
    last = now
    return true
  }
}
