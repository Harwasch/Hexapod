import DroneKit
import DroneSimulated
import Foundation

/// Wall time for computation is separate from the virtual flight clock.
/// Count one limiting stage per translation request, downstream first.
struct Breakdown: Codable {
  var landingReason: String?
  var shaftAge: Double?
  var landingRadius: Double?
  var remainingAtLand: Double?
  var forced: Bool { landingReason != "explorer" || shaftAge == nil }
  var planningMS = 0.0
  var spin = 0.0
  var viewsPerMinute: Double?
  var settlingSeconds: Double?
  var flyingSeconds: Double?
  var airHoverSeconds: Double?
  var padTimeouts: Int?
  var awaitingGuardLanding: Bool?
  var hover = 0.0
  var turn = 0.0
  var travel = 0.0
  var metres = 0.0
  var returnTime = 0.0
  var returning = false
  var returnMetres = 0.0
  var directHome = 0.0
  var limits = [String: Double]()

  // Record the first actual LAND, before repeated commands or the
  // aircraft's subsequent .landing state can hide its original cause.
  mutating func land(
    state: SimulationState, pose: PoseEstimate, decision: FlightGuardCore.Decision,
    profile: DroneProfile, map: any FreeSpace
  ) {
    guard landingReason == nil else { return }
    guard decision.action == .land || decision.action == .forceLand else {
      if state.flight == .landing { landingReason = "aircraft" }
      return
    }
    landingReason = String(describing: decision.reason)
    remainingAtLand = state.telemetry.batteryPercent.map { profile.flightSeconds * $0 / 100 }
    let h =
      profile.halfExtents.norm + 0.08
      + pose.sweepBound(
        age: state.now - min(pose.time, state.telemetry.receivedAt), speed: 0,
        braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    guard pose.source == .camera, let p = pose.body?.position, h.isFinite else { return }
    landingRadius = h
    if case .clear(_, let t) = map.landingShaft(at: p, halfExtents: P(repeating: h)),
      (0...0.5).contains(state.now - t)
    {
      shaftAge = state.now - t
    }
  }

  mutating func count(
    state: SimulationState, pose: PoseEstimate, wish: FlightWish,
    decision: FlightGuardCore.Decision, profile: DroneProfile, planner: String
  ) {
    let tick = 0.05
    if state.flight == .flying { flyingSeconds = (flyingSeconds ?? 0) + tick }
    let speed = state.truth.velocity.norm
    if wish.phase == .goHome && !returning {
      directHome = (state.truth.body.position - state.truth.world.launch.position).norm
      returning = true
    }
    if returning {
      returnTime += tick
      returnMetres += tick * speed
    }
    metres += tick * speed
    if speed > 0.05 {
      travel += tick
    } else if abs(wish.turn) > 0.1 {
      turn += tick
    } else {
      hover += tick
    }
    guard abs(wish.turn) <= 0.1, wish.phase == .explore || wish.phase == .goHome,
      let rates = profile.fullStick
    else {
      return
    }
    let asked = wish.velocity.norm
    let s = decision.sticks
    let sent = P(s.right * rates.right, s.up * rates.up, s.forward * rates.forward).norm
    let cause: String
    if decision.reason != .explorer {
      cause = "guard \(decision.reason)"
    } else if max(abs(s.up), abs(s.right), abs(s.forward)) >= 0.9999 {
      cause = "stick"
    } else if sent < asked - 0.001 {
      cause = "guard sweep"
    } else if asked >= profile.speedCap - 0.001 {
      cause = "cap"
    } else if asked >= profile.speedCap * pose.confidence - 0.001 {
      cause = "confidence"
    } else {
      cause = planner
    }
    limits[cause, default: 0] += tick
  }
}
