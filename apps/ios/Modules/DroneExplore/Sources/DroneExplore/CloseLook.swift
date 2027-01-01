import DroneKit
import Foundation

/// A new obstruction in the current stopping box deserves a new bearing.
/// This is a camera and motion request. It cannot clear a voxel.
struct CloseLook {
  private(set) var target: Key?
  private var camera = PassCamera()
  private var until = -Double.infinity
  private var next = -Double.infinity
  private var origin = Point.zero
  private var side = Point.zero

  mutating func request(
    _ survey: Survey, pose: PoseEstimate, telemetry: Telemetry, profile: DroneProfile,
    now: Double, canMove: Bool, clearance: HoverClearance = HoverClearance()
  ) -> FlightWish? {
    guard target != nil || !survey.newlyClosed.isEmpty else { return nil }
    let map = survey.volume
    guard pose.forApproach(at: now), let optical = pose.camera, optical.sane,
      let measured = telemetry.gimbalPitch, profile.gimbalRange.contains(measured),
      let body = pose.body, let sweep = BrakeSweep(
        pose: pose, telemetry: telemetry, profile: profile, launch: map.launch, now: now)
    else { return nil }
    let p = body.position
    if now >= until { target = nil }
    if target == nil, now >= next, (0...0.5).contains(now - map.observation) {
      let h = sweep.stationBox(speed: 0.2)
      guard h.sane else { return nil }
      // Select deterministically when several touched cells close together.
      let lo = Key(p - h), hi = Key(p + h)
      target = survey.newlyClosed.filter { k in
        k.x >= lo.x && k.x <= hi.x && k.y >= lo.y && k.y <= hi.y && k.z >= lo.z && k.z <= hi.z
          && map.evidence.front(k)?.clears(k, from: p, to: p, half: h) != true
      }.min { a, b in
        let x = (a.centre - p).length, y = (b.centre - p).length
        return x == y ? a < b : x < y
      }
      guard let target else { return nil }
      origin = p
      until = now + 1.5
      next = now + 8
      camera = PassCamera()
      side = .zero
      let delta = target.centre - p
      let width = hypot(delta.x, delta.z)
      if width > 0.1 {
        let lateral = Point(-delta.z, 0, delta.x) / width
        let box = clearance.required(over: sweep.stationBox(speed: 0.15))
        for v in [lateral, -lateral] where map.clear(p, p + v * 0.18, box) {
          side = v
          break
        }
      }
    }
    guard let target, map.state(target) == .solid else { return nil }
    let delta = target.centre - optical.position
    let yaw = wrapped(atan2(delta.x, -delta.z) - body.yaw)
    let pitch = min(0.48, max(-0.48, atan2(delta.y, hypot(delta.x, delta.z))))
    let tilt = camera.slew(
      .station(target.centre), pitch: pitch, measured: measured, picture: pose.time, now: now,
      profile: profile)
    // A veto on hover also vetoes the gimbal on the pinned guard. Keep
    // the look bounded. Never yaw or translate through an unproved stop.
    let box = sweep.stationBox(speed: 0)
    guard canMove,
      map.freeTravel(from: p, along: [0, 1, 0], halfExtents: box, limit: 0.001) == 0.001
    else { return FlightWish(phase: .hover, gimbalPitch: tilt) }
    if abs(yaw) > 0.35 {
      return FlightWish(phase: .turn, turn: min(0.26, max(-0.26, yaw)), gimbalPitch: tilt)
    }
    let sideBox = clearance.required(over: sweep.stationBox(speed: 0.15))
    if side != .zero, (p - origin).length < 0.18,
      map.clear(p, origin, sideBox), map.clear(p, origin + side * 0.18, sideBox)
    {
      return FlightWish(phase: .explore, velocity: side * 0.15, gimbalPitch: tilt)
    }
    return FlightWish(phase: .hover, gimbalPitch: tilt)
  }
}
