import DroneKit
import Foundation

/// Geometry and timing for an advisory only. These numbers never authorise
/// descent. The actual image check still projects every corner of the prism.
public struct LandingVisibility: Sendable {
  /// Camera height above support at which the last corner enters the
  /// calibrated image. Below this even a perfect texture cannot help.
  public let minimumHeight: Double

  public init?(frame: CameraFrame, pose: PoseEstimate, halfWidth: Double, verticalError: Double) {
    let k = frame.lens
    guard pose.time == frame.time, pose.preciseCameraLock(), let body = pose.body,
      let camera = pose.camera, k.calibrated, (0.05...1).contains(halfWidth),
      (0...0.3).contains(verticalError),
      k.checked(frame.width, frame.height, count: frame.luma.count) != nil
    else { return nil }
    let q = camera.rotation
    guard abs((q * q).sum() - 1) <= 1e-5 else { return nil }
    let inverse = Pose(position: .zero, rotation: [-q.x, -q.y, -q.z, q.w])
    let down = inverse.padRotate([0, -1, 0])
    guard down.z < -0.9 else { return nil }
    // Express each frustum plane as a positive inward distance.
    // Keep the one-pixel interpolation border of the native matcher.
    func planes(_ v: SIMD3<Double>) -> SIMD4<Double> {
      let u = k.fx * v.x, y = k.fy * v.y
      let mx = 1.5 / Double(frame.width), my = 1.5 / Double(frame.height)
      return [u - (k.cx - mx) * v.z, -u - (1 - k.cx - mx) * v.z,
        -y - (k.cy - my) * v.z, y - (1 - k.cy - my) * v.z]
    }
    let growth = planes(down)
    guard growth.min() > 0 else { return nil }
    let d = body.position - camera.position
    var height = 0.0
    for x in [-halfWidth, halfWidth] {
      for z in [-halfWidth, halfWidth] {
        let a = planes(inverse.padRotate([d.x + x, 0, d.z + z]))
        height = max(height, (-a / growth).max())
      }
    }
    guard height.isFinite, d.x.isFinite, d.z.isFinite else { return nil }
    minimumHeight = height + verticalError
  }

  public struct Gap: Sendable {
    public let age, descentSpeed, secondsToContact: Double
  }

  /// Constant-speed projection, not a guarantee. With no earlier positive
  /// view there is no known interval to bridge. Never synthesise a stamp.
  public func gap(now: Double, lastClear: LandingView?, height: Double, contactHeight: Double,
    descentSpeed: Double) -> Gap?
  {
    guard let view = lastClear, now.isFinite, now >= view.time, height < minimumHeight,
      height >= contactHeight, contactHeight >= 0, descentSpeed.isFinite, descentSpeed > 0
    else { return nil }
    return Gap(age: now - view.time, descentSpeed: descentSpeed,
      secondsToContact: (height - contactHeight) / descentSpeed)
  }
}
