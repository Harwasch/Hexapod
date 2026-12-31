import Foundation

/// Sufficient proof for a single change of translation. All timing, error,
/// disturbance and response constants below are simulation assumptions only.
/// See Transition.md and the transition bench key.
struct Transition: Sendable {
  typealias Vector = SIMD3<Double>
  static let priorLimit = 0.60 // simulated automatic climb, m/s
  let body: Vector
  let map: Vector

  static func conflict(_ visual: Vector, _ controller: Vector, sigma: Double) -> Bool {
    // Simulated body speed is exact at sampling. Don't expand the agreement
    // threshold for possible skew or bias. Both are charged in the sweep.
    let delta = visual - controller
    return !((delta * delta).sum().squareRoot() <= 3 * sigma)
  }

  init?(profile: DroneProfile, pose: PoseEstimate, controller: Vector,
    age: Double, command: Double, discrepancy: Double)
  {
    guard profile.simulated, profile.model == "Simulated", profile.speedCap == 3,
      profile.halfExtents == [0.14, 0.06, 0.14], profile.wind == 0.45, let full = profile.fullStick,
      full.right == 3, full.up == 0.8, full.forward == 3, full.turn == 1,
      let brake = full.braking, brake == 1.2,
      pose.source == .camera, pose.usableLock, let visual = pose.velocity,
      !Self.conflict(visual, controller, sigma: pose.velocityError),
      (0...0.5).contains(age), command > 0, command <= 0.5,
      discrepancy.isFinite, discrepancy >= 0 else { return nil }

    let measured = max((visual * visual).sum(), (controller * controller).sum()).squareRoot()
    guard measured <= 0.5 else { return nil }

    // Upper bound for ANY acceleration history. In particular this permits
    // instant acceleration to the largest retained input, in any direction.
    // The simulated actuator and velocity filters are convex at every substep.
    let speed = Self.priorLimit
    let elapsed = age + 0.085 // camera receipt lag, also covers 40 ms FC lag
    let change = 0.10 + 0.25 // delivery then stick expiry
    let reaction = 0.35     // independent fresh stop even at the last instant
    let powered = elapsed + change + reaction
    // In addition to the profile brake, stress a 25% weaker emergency stop.
    // The integral of the two filter tails is <= speed * (0.075 + 0.16).
    let stopTime = speed / (0.75 * brake)
    let stop = max(speed * stopTime / 2, speed * (0.075 + 0.16))
    let horizon = powered + stopTime
    let errors = 3 * max(0.01, pose.velocityError) + 0.03 // extra FC bias reserve
    let position = 3 * max(0.01, pose.error) + errors * elapsed
    let reach = position + speed * powered + stop + (profile.wind + errors) * horizon
    guard reach.isFinite else { return nil }

    // The simulated body is level. Enclose every yaw, then exclude the
    // simulator's entire 47 cm obstacle-response zone to bound extra forces.
    let h = profile.halfExtents
    let radius = hypot(h.x, h.z)
    let dimensions = Vector(radius, h.y, radius) + Vector(repeating: 0.08)
    let uncertainty = Vector(repeating: reach) + Vector(0, discrepancy, 0)
    body = dimensions + uncertainty
    map = Vector(max(0.47, dimensions.x), max(0.47, dimensions.y),
      max(0.47, dimensions.z)) + uncertainty
  }

  func fits(at p: Vector, in space: any FreeSpace, boundary: MissionGuard) -> Bool {
    // Probe horizontally so the launch shaft exception never applies. Unknown,
    // truncated, NaN and over-reported clearance all fail closed.
    let probe = 0.001
    guard let ceiling = space.ceiling, ceiling.isFinite, p.y + body.y < ceiling,
      boundary.allows(p, p, box: body) else { return false }
    return space.freeTravel(from: p, along: [-1, 0, 0], halfExtents: map, limit: probe) == probe
  }
}
