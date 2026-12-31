import DroneKit
import Foundation

extension PoseEstimate {
  /// The former confidence cap 0.05 / sigma implied 20 cm at 0.75,
  /// now including drift since exposure. Confidence can only veto a fix.
  func forApproach(at now: Double) -> Bool {
    source == .camera && confidence >= 0.75 && positionBound(age: now - time) <= 0.20
  }

  func forBearing(at now: Double) -> Bool {
    source == .camera && camera != nil && confidence >= 0.65
      && positionBound(age: now - time) <= 3 * (0.05 / 0.65)
  }

  /// A weaker picture may support relocalization or a checked return,
  /// never a close approach. Confidence above 0.5 implied a strict 30 cm limit.
  func forRecovery(at now: Double) -> Bool {
    source == .camera && positionBound(age: now - time) < 0.30
  }
}

extension Volume {
  /// Above the local limit require a second full error radius of
  /// observed air on every side, in addition to the stationary stop.
  /// This only admits a transit plan. Each translation still spends the
  /// current bound again on the entire directional brake sweep.
  func allowsTransit(_ pose: PoseEstimate, at now: Double, profile: DroneProfile) -> Bool {
    let age = now - pose.time
    let bound = pose.positionBound(age: age)
    guard let p = pose.body?.position, p.sane, bound.isFinite else { return false }
    if pose.source == .camera && bound <= 0.20 { return true }
    guard atlas != nil, bound <= (pose.source == .gps ? 3 : 1.5),
      let brake = profile.fullStick?.braking
    else { return false }
    let stop = pose.sweepBound(age: age, speed: 0, braking: brake, wind: profile.wind)
    let half = Point(repeating: profile.halfExtents.length + 0.08 + stop + bound)
    return freeTravel(from: p, along: Point(1, 0, 0), halfExtents: half, limit: 0.001) == 0.001
  }
}
