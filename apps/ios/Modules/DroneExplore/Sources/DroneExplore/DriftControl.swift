import DroneKit
import Foundation

/// FlightGuard checks *each* velocity in world coordinates. Never average
/// conflicting measurements, or substitute the previous command for either.
struct DriftControl {
  static let stop = 0.03
  static let timeout = 2.0
  static let cruise = 0.62  // 6 cm/s of cross drift at < 0.1 rad
  private var waiting: Double?
  var waitingForMotion: Bool { waiting != nil || expired }
  private var anchor: Point?
  private var last: Double?
  private var quiet: (picture: Double, telemetry: Double)?
  private var moving: Point?
  private(set) var expired = false

  func waited(at now: Double) -> Double { waiting.map { now - $0 } ?? 0 }

  // A neutral air measurement ends the positioning move. Its 21 s
  // duration cannot count toward the next two-second settling window.
  mutating func measureAir() { self = DriftControl() }

  mutating func brake() {
    moving = nil
    quiet = nil
  }

  static func worldVelocity(_ velocity: Point, body: Pose) -> Point {
    // Use the guard's normalization even for near-unit quaternions.
    let q = body.rotation
    let axis = Point(q.x, q.y, q.z)
    return velocity + (2 / (q * q).sum()) * axis.cross(q.w * velocity + axis.cross(velocity))
  }

  /// A direction within both measured cones. Bend from their bisector
  /// toward the target by at most the angle remaining in the tighter cone.
  static func ray(toward goal: Point, visual: Point, controller: Point) -> Point? {
    guard goal.sane, abs(goal.length - 1) < 1e-6, visual.sane, controller.sane else { return nil }
    let active = [visual, controller].filter { $0.length > stop }.map { $0 / $0.length }
    guard !active.isEmpty else { return goal }
    func accepted(_ v: Point) -> Bool {
      active.allSatisfy { ($0 * v).sum() >= cos(0.1) }
    }
    if accepted(goal) { return goal }
    let sum = active.reduce(Point.zero, +)
    guard sum.length > 1e-6 else { return nil }
    let centre = sum / sum.length
    let dot = (centre * goal).sum()
    guard dot >= 0.8, accepted(centre) else { return nil }
    let tangent = goal - centre * dot
    guard tangent.length > 1e-8 else { return centre }
    let spread = acos(min(1, max(-1, (active[0] * centre).sum())))
    let angle = min(acos(min(1, dot)), max(0, 0.098 - spread))
    let candidate = centre * cos(angle) + tangent * (sin(angle) / tangent.length)
    return accepted(candidate) ? candidate : centre
  }

  /// Called only with a registered visual lock. The proof closure must
  /// price the actual requested direction, including a return to the start
  /// of the sweep. It may reduce speed but cannot increase it.
  mutating func shape(
    _ wish: FlightWish, position p: Point, visual: Point?, controller: Point?,
    picture: Double, telemetry: Double, now: Double,
    prove: (Point, Double) -> Double
  ) -> FlightWish {
    let hold = FlightWish(phase: .hover, gimbalPitch: wish.gimbalPitch)
    expired = false
    guard wish.phase == .turn || wish.phase == .explore || wish.phase == .goHome else {
      self = DriftControl()
      return wish
    }
    guard p.sane, wish.velocity.sane, wish.turn.isFinite, now.isFinite, now >= (last ?? now),
      (0...0.5).contains(now - picture), (0...0.5).contains(now - telemetry)
    else {
      self = DriftControl()
      return hold
    }
    if let last, now - last > 0.25 {
      moving = nil
      quiet = nil
    }
    last = now
    guard let controller, controller.sane, let visual, visual.sane else {
      // Missing speeds cannot count as evidence that we have stopped.
      quiet = nil
      moving = nil
      waiting = waiting ?? now
      if now - (waiting ?? now) >= Self.timeout {
        self = DriftControl()
        expired = true
      }
      return hold
    }
    let speed = wish.velocity.length
    let still = max(visual.length, controller.length) < Self.stop
    if !still { quiet = nil }
    if still && quiet == nil { quiet = (picture, telemetry) }
    let settled = quiet.map { picture - $0.picture >= 0.09 && telemetry > $0.telemetry } ?? false
    guard speed > 0.001, wish.phase != .turn else {
      moving = nil
      waiting = nil
      anchor = nil
      var turn = wish
      turn.velocity = .zero
      if !settled { turn.turn = max(-0.09, min(0.09, turn.turn)) }
      return turn
    }
    let goal = wish.velocity / speed
    // Centimetres of pose noise can move a nearby bearing by several
    // degrees. Keep flying the last accepted line in that deadband. A
    // larger change is a new leg, which must brake before turning.
    if let moving, (moving * goal).sum() < cos(0.24) {
      // Brake first, even if the next segment would be proved clear.
      self.moving = nil
      quiet = nil
      waiting = now
      anchor = p
      return hold
    }
    let aim = moving ?? goal
    let candidate = Self.ray(toward: aim, visual: visual, controller: controller)
    // The held line is only a preference. Both live cones and the
    // bidirectional sweep are still required on every tick.
    let ray = candidate.flatMap { v -> Point? in
      guard let moving else { return v }
      return (moving * v).sum() >= cos(0.1) ? v : nil
    }
    if moving == nil || ray == nil {
      moving = nil
      waiting = waiting ?? now
      anchor = anchor ?? p
      let elapsed = now - (waiting ?? now)
      if elapsed >= Self.timeout {
        self = DriftControl()
        expired = true
        return hold
      }
      // First let the aircraft's position controller damp the residual.
      // A still start needs two independent observations. A rolling
      // start must already be pointing toward the goal.
      if !settled && (still || elapsed < 0.3 || ray == nil) {
        if !still, elapsed >= 0.5, let anchor {
          let correction = anchor - p
          if correction.length > 0.025, correction.length < 0.15,
            let back = Self.ray(
              toward: correction / correction.length, visual: visual, controller: controller)
          {
            let cap = min(0.05, speed, correction.length)
            let allowed = prove(back, cap)
            if allowed.isFinite && allowed > 0 {
              return .init(
                phase: wish.phase, velocity: back * min(cap, allowed), gimbalPitch: wish.gimbalPitch
              )
            }
          }
        }
        return hold
      }
    }
    guard let ray else { return hold }
    let checked = prove(ray, speed)
    guard checked.isFinite, checked > 0 else {
      moving = nil
      waiting = waiting ?? now
      return hold
    }
    moving = ray
    waiting = nil
    anchor = nil
    var result = wish
    result.velocity = ray * min(speed, checked)
    // A simultaneous yaw above the guard threshold suppresses all
    // translation. Keep the camera steady when following a bent path.
    result.turn = (ray * goal).sum() < cos(0.01) ? 0 : min(0.09, max(-0.09, wish.turn))
    return result
  }

  static func speed(
    direction v: Point, request: Double, pose: PoseEstimate, telemetry: Telemetry,
    profile: DroneProfile, map: Volume, now: Double
  ) -> Double {
    guard let p = pose.body?.position, pose.source == .camera,
      pose.forRecovery(at: now) || map.allowsTransit(pose, at: now, profile: profile),
      let brake = profile.fullStick?.braking, brake > 0, request.isFinite, request > 0
    else { return 0 }
    let age = now - min(pose.time, telemetry.receivedAt)
    let cruise = profile.simulated ? profile.speedCap : min(1.5, profile.speedCap)
    let cap = min(cruise, map.speedLimit(at: p, along: v))
    var speed = min(request, cap * pose.confidence)
    let extent = profile.halfExtents
    let radius = hypot(extent.x, extent.z)
    let box = Point(radius, extent.y, radius) + 0.08
    while speed > 0.01 {
      let radius = pose.sweepBound(age: age, speed: speed, braking: brake, wind: profile.wind)
      let length = speed * (0.35 + age) + speed * speed / (2 * brake)
      let position = pose.positionBound(age: age)
      let extra = position > 0.20 && map.atlas != nil ? position : 0
      let envelope =
        box + radius + extra + length * hypot(v.x, v.z) * sin(0.15 + 0.1 * (0.35 + age))
      guard envelope.sane else { return 0 }
      if map.freeTravel(from: p, along: v, halfExtents: envelope, limit: length) == length,
        map.freeTravel(from: p + v * length, along: -v, halfExtents: envelope, limit: length)
          == length
      {
        return min(
          speed,
          pose.motionLimit(
            age: age, clearance: radius, travel: length, braking: brake, cap: cap,
            wind: profile.wind))
      }
      speed *= 0.75
    }
    return 0
  }
}

/// A settled start is always preferred. A recent guard acknowledgement
/// permits asking about ONE slow transition while waiting for cross drift
/// to fade. A blocked transition restores strict settling for the sortie.
/// No guard feedback (including legacy callers) means strict settling.
struct GuardResponse {
  private var acknowledged = -Double.infinity
  private var awaiting = false
  private var declined = false

  mutating func observe(_ reason: FlightGuardCore.Reason, at now: Double) {
    if awaiting && reason != .explorer { declined = true }
    awaiting = false
    acknowledged = reason == .explorer ? now : -.infinity
  }

  mutating func transition(
    _ wish: FlightWish, waited: Double, visual: Point?, controller: Point?,
    sigma: Double, now: Double, prove: (Point, Double) -> Double
  ) -> FlightWish? {
    guard !declined, !awaiting, (0...0.15).contains(now - acknowledged),
      (0.5..<DriftControl.timeout).contains(waited), wish.velocity.sane,
      wish.velocity.length > 0.01, wish.phase == .explore || wish.phase == .goHome,
      let visual, let controller, visual.sane, controller.sane,
      sigma.isFinite, sigma >= 0, (visual - controller).length <= 3 * sigma,
      (visual * controller).sum() >= 0, max(visual.length, controller.length) <= 0.10
    else { return nil }
    let aim = wish.velocity / wish.velocity.length
    guard DriftControl.ray(toward: aim, visual: visual, controller: controller) == nil else {
      return nil
    }
    let speed = min(0.2, wish.velocity.length)
    let clear = prove(aim, speed)
    guard clear.isFinite, clear > 0 else { return nil }
    awaiting = true
    return .init(
      phase: wish.phase, velocity: aim * min(speed, clear), gimbalPitch: wish.gimbalPitch)
  }
}
