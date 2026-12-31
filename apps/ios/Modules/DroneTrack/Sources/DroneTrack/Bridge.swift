import CTracking
import DroneKit
import Foundation

/// Independent of the map and estimator. A failed bridge discards the
/// picture pair. Only a new usable camera measurement can restart it.
struct HoverBridge {
  private var anchor: PoseEstimate?
  private var image: CameraFrame?
  private var motion: Telemetry?
  private var bound = 0.0

  mutating func update(
    _ frame: CameraFrame, _ sample: Telemetry?, _ estimate: PoseEstimate,
    allowed: Bool
  ) -> PoseEstimate? {
    guard allowed, let sample, sample.flight == .flying, !sample.landingDemanded,
      (0...0.15).contains(frame.time - sample.receivedAt),
      let v = sample.velocity, (v * v).sum() <= 0.01,
      let angles = sample.attitude, abs(angles.x) < 0.6, abs(angles.z) < 0.6, abs(angles.y) < 1e5,
      let pitch = sample.gimbalPitch, abs(pitch) <= Double.pi / 2
    else {
      self = Self()
      return nil
    }
    if estimate.usableLock {
      self = Self()
      if estimate.source == .camera && estimate.camera != nil && estimate.time == frame.time
        && estimate.positionBound(age: 0) <= 0.15
      {
        anchor = estimate
        image = frame
        motion = sample
        bound = estimate.positionBound(age: 0)
      }
      return nil
    }
    guard let anchor, let body = anchor.body, let old = image, let before = motion,
      let previous = before.attitude, let oldPitch = before.gimbalPitch,
      sample.receivedAt > before.receivedAt,
      before.sourceOrder.map({ (sample.sourceOrder ?? 0) > $0 }) ?? true,
      (0.001...0.21).contains(frame.time - old.time),
      (0.001...0.35).contains(frame.time - anchor.time),
      frame.width == old.width, frame.height == old.height, old.lens == frame.lens,
      let lens = frame.lens.checked(frame.width, frame.height, count: frame.luma.count)
    else {
      self = Self()
      return nil
    }
    let dt = frame.time - old.time
    let yaw = (angles.y - previous.y).remainder(dividingBy: 2 * Double.pi)
    let tilt = pitch + angles.x
    let start = oldPitch + previous.x
    guard abs(yaw) < 0.06 + 2 * dt, abs(tilt - start) < 0.06 + 2 * dt,
      dt_rotation(lens, old.luma, frame.luma, yaw, start, tilt) != 0
    else {
      self = Self()
      return nil
    }
    // Retain the last observed body centre. Even stuck-zero speed must
    // pay for the entire 2 m/s reachable ball, plus residual exposure
    // skew at both ends. Add half a 0.1 m/s bin on each axis, 0.05 m/s
    // bias and the sample age, without averaging repeated readings.
    let speed = sqrt((v * v).sum()) + sqrt(3) * 0.05 + 0.05
    if old.time == anchor.time { bound += 2 * 0.16 }
    bound += 2 * dt + speed * (dt + frame.time - sample.receivedAt)
    guard bound <= 1 else {
      self = Self()
      return nil
    }
    image = frame
    motion = sample
    return PoseEstimate(
      time: anchor.time, state: .weak, body: body, error: bound / 3,
      confidence: 0, velocityError: 2)
  }
}
