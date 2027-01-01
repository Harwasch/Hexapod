import DroneKit
import Foundation

/// Preflight a leg with the measurements paired to this picture. FlightGuard
/// rechecks with live telemetry, its own launch reference and any blind drift.
struct BrakeSweep {
  private let position: Point
  private let age: Double
  private let pose: PoseEstimate
  private let profile: DroneProfile
  private let brake: Double
  private let hull: Point
  private let measured: [Point]
  private let momentum: Double
  private var reaction: Double { 0.35 + age }

  init?(pose: PoseEstimate, telemetry: Telemetry, profile: DroneProfile, launch: Point, now: Double) {
    guard pose.usableLock, let body = pose.body, body.sane,
      let visual = pose.velocity, visual.sane, let fc = telemetry.velocity, fc.sane,
      let height = telemetry.height, height.isFinite, launch.sane,
      (0...0.5).contains(now - telemetry.receivedAt), (0...0.5).contains(now - pose.time),
      let brake = profile.fullStick?.braking, brake > 0, brake.isFinite,
      profile.halfExtents.sane, profile.halfExtents.min() > 0
    else { return nil }
    self.brake = brake
    self.pose = pose
    self.profile = profile
    position = body.position
    age = now - min(pose.time, telemetry.receivedAt)
    measured = [visual, DriftControl.worldVelocity(fc, body: body)]
    momentum = measured.map(\.length).max() ?? 0
    let vertical = DriftControl.worldVelocity([0, 1, 0], body: body)
    let tilt = hypot(vertical.x, vertical.z)
    let h = profile.halfExtents
    let radius = hypot(h.x, h.z)
    let horizontal = radius + tilt * h.y
    let discrepancy = abs(position.y - (launch.y + height))
    hull = Point(horizontal, h.y + tilt * radius + discrepancy, horizontal) + 0.08
  }

  private func stop(_ speed: Double) -> Double {
    reaction * speed + speed * speed / (2 * brake)
  }

  private func radius(_ speed: Double) -> Double {
    pose.sweepBound(age: age, speed: max(momentum, speed), braking: brake, wind: profile.wind)
  }

  private func box(speed: Double, horizontal: Double, drift: Double) -> Point {
    let spread = stop(speed) * horizontal * sin(0.15 + 0.1 * reaction)
    return hull + radius(speed) + drift + Point(spread, 0, spread)
  }

  /// Hover probes one millimetre upward. Its cross drift is horizontal
  /// speed, even when the preceding translation was perfectly aligned.
  var hoverBox: Point {
    let drift = measured.map { stop(hypot($0.x, $0.z)) }.max() ?? 0
    // FlightGuard prices even this short vertical probe by inverting
    // the stop distance. At rest that still adds about a millimetre.
    let a = brake * reaction
    let probe = max(0, sqrt(a * a + 2 * brake * 0.001) - a)
    return box(speed: probe, horizontal: 0, drift: drift) + Point(0, 0.001, 0)
  }

  /// Bound both the horizontal sweep and the hover probe made if
  /// commanded to brake anywhere on the leg. While moving, the latter
  /// sees the full horizontal speed as cross drift. Take the larger
  /// envelope on each axis, including the probe's upward millimetre.
  func motion(at speed: Double) -> MotionPrice {
    let travel = stop(speed)
    let stopping = stop(max(momentum, speed))
    let spread = travel * sin(0.15 + 0.1 * reaction)
    let span = max(stopping, stop(momentum) + spread)
    let half = hull + Point(repeating: radius(speed)) + Point(span, stopping + 0.001, span)
    return MotionPrice(box: half, stop: travel)
  }

  /// Before ranking destinations the bearing is unknown. Price the maximum
  /// heading spread, then check the actual direction again before moving.
  func stationBox(speed: Double) -> Point {
    box(speed: speed, horizontal: 1, drift: stop(momentum))
  }

  private func clears(
    _ direction: Point, speed: Double, drift: Double, in map: Volume, reverse: Bool
  ) -> Bool {
    let length = stop(speed)
    let end = position + direction * length
    let bound = pose.positionBound(age: age)
    let extra = map.atlas != nil && bound > 0.20 ? bound : 0
    let swept = box(speed: speed, horizontal: hypot(direction.x, direction.z), drift: drift) + extra
    // freeTravel checks the confirmed mission and original parcel using
    // Mission.allows over the entire segment, as well as the voxel sweep.
    guard swept.sane, end.sane,
      map.freeTravel(from: position, along: direction, halfExtents: swept, limit: length) == length
    else { return false }
    return !reverse
      || map.freeTravel(from: end, along: -direction, halfExtents: swept, limit: length) == length
  }

  func speed(along v: Point, request: Double, in map: Volume) -> Double {
    guard v.sane, abs(v.length - 1) < 1e-6, request.isFinite, request > 0 else { return 0 }
    let drift = measured.map { stop($0.cross(v).length) }.max() ?? 0
    // Unlike an intended move, neither measured brake may be shortened.
    for rate in measured where rate.length > 0 {
      guard clears(rate / rate.length, speed: rate.length, drift: drift, in: map, reverse: false)
      else { return 0 }
    }
    let cruise = profile.simulated ? profile.speedCap : min(1.5, profile.speedCap)
    let cap = min(cruise, map.speedLimit(at: position, along: v))
    guard cap.isFinite, cap > 0 else { return 0 }
    var speed = min(request, cap * pose.confidence)
    while speed > 0.01 {
      if clears(v, speed: speed, drift: drift, in: map, reverse: true) {
        return min(
          speed,
          pose.motionLimit(
            age: age, clearance: radius(speed), travel: stop(speed), braking: brake,
            cap: cap, wind: profile.wind))
      }
      speed *= 0.75
    }
    return 0
  }
}
