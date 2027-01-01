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

  /// Required distance from the last depth origin to a wall. A person
  /// can appear a metre in front of it and approach until we are stopped.
  /// Do not discount measured momentum just because a smaller wish fits.
  func foregroundStop(axis: Point, speed: Double, elapsed: Double, origin: Point)
    -> (distance: Double, box: Point)
  {
    let v = max(momentum, speed)
    let drift = measured.map { stop($0.cross(axis).length) }.max() ?? 0
    let horizontal = hypot(axis.x, axis.z)
    // Retain the be0738b54 allowance even on kits which count delay
    // differently. A newer kit can also demand a larger radius.
    let rate = 3 * max(0.01, pose.velocityError) + profile.wind
    let pinned = pose.positionBound(age: age) + profile.wind * age + rate * (reaction + v / brake)
    let extra = max(0, pinned - radius(v))
    let half = box(speed: v, horizontal: horizontal, drift: drift) + extra
    let support = (Point(abs(axis.x), abs(axis.y), abs(axis.z)) * half).sum()
    let shift = (position - origin).length
    let travel = max(shift, v * elapsed)
    let closing = RangeSpeed.approach * (elapsed + reaction + v / brake)
    return (
      support + stop(v) + travel + closing + RangeSpeed.intrusion,
      half + shift)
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
