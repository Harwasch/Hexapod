import DroneKit
import Foundation

/// Choose a bearing in world coordinates. A moving camera can otherwise
/// chase a different set of projected points on every control tick.
struct BearingCommitment {
  static let dwell = 1.2
  private(set) var yaw: Double?
  private var since = 0.0
  private var challenger: Double?
  private var first = 0.0
  private var last = -Double.infinity

  mutating func choose(_ candidate: Double, advantage: Double, at time: Double) -> Double {
    guard let current = yaw else {
      since = time
      yaw = candidate
      return candidate
    }
    guard time >= since, abs(wrapped(candidate - current)) > 0.15,
      advantage.isFinite, advantage >= 0.25
    else {
      challenger = nil
      return current
    }
    // Repeated control ticks on a frozen picture cannot establish support.
    if let challenger, abs(wrapped(candidate - challenger)) < 0.2, time - last <= 0.25 {
      if time - since >= Self.dwell && time - first >= 0.6 {
        self.challenger = nil
        yaw = candidate
        since = time
      }
    } else {
      challenger = candidate
      first = time
    }
    last = time
    return yaw ?? current
  }
}

struct Recovery {
  private var interrupted: Double?
  private var clearSince: Double?
  enum Action { case hold, retreat, resume }

  mutating func lost(at now: Double) {
    interrupted = interrupted ?? now
    clearSince = nil
  }

  /// Only a fresh, usable camera lock reaches this point. A retreat is a
  /// request to recheck the sweep, never permission to coast through loss.
  mutating func action(strong: Bool, picture: Double, now: Double) -> Action {
    if !strong {
      lost(at: now)
      return now - (interrupted ?? now) >= 0.5 ? .retreat : .hold
    }
    guard interrupted != nil else { return .resume }
    guard let start = clearSince else {
      clearSince = picture
      return .hold
    }
    guard picture - start >= 0.15 else { return .hold }
    self = Recovery()
    return .resume
  }
}

enum CameraPass: Equatable {
  case approach(Point)
  case station(Point)
  case strip(Point)
  case home
  case pad
  case level
  case sampling
}

struct PassCamera {
  /// The bearing and tilt scored at a station are for its photographs.
  /// Preserve the horizon on the approach, even if that view is steep.
  static func view(goal: Point, travelling: Bool, pitch: Double) -> (
    pass: CameraPass, pitch: Double
  ) {
    travelling ? (.approach(goal), 0) : (.station(goal), min(0.35, max(-0.48, pitch)))
  }

  private(set) var pass: CameraPass?
  private(set) var target = 0.0
  private var command: Double?
  private var lastPicture = -Double.infinity
  private var lastTime = -Double.infinity

  /// One target per pass. Bound both command motion and the remaining
  /// travel from measured pitch, even after a guard refusal or a lost frame.
  mutating func slew(
    _ next: CameraPass, pitch: Double, measured: Double, picture: Double, now: Double,
    profile: DroneProfile
  ) -> Double? {
    guard picture.isFinite, picture > lastPicture, now.isFinite, now > lastTime,
      profile.gimbalRange.contains(measured), pitch.isFinite, profile.lens.calibrated,
      profile.lens.fy.isFinite, profile.lens.fy > 0
    else { return nil }
    if pass != next {
      pass = next
      target = min(profile.gimbalRange.upperBound, max(profile.gimbalRange.lowerBound, pitch))
    }
    let previous = command ?? measured
    let elapsed = min(0.1, now - lastTime, picture - lastPicture)
    lastPicture = picture
    lastTime = now
    let limit = min(0.04 / profile.lens.fy, 0.35 * elapsed)
    // Use the same closed interval for the initial command and every
    // retry. Subtracting the rounded command from the measurement can
    // otherwise make a refused step appear too large to ever send again.
    let reachable = (measured - 0.035)...(measured + 0.035)
    guard reachable.contains(previous) else { return nil }
    let step = max(-limit, min(limit, target - previous))
    let value = max(reachable.lowerBound, min(reachable.upperBound, previous + step))
    command = value
    return value
  }
}

extension Recovery {
  /// Keep an interrupted goal through at most eight seconds of recovery
  /// including the first 1.5 s. A weak fix still cannot restart the leg.
  static func canKeepGoal(now: Double, firstDeadline: Double, spare: Double) -> Bool {
    now.isFinite && firstDeadline > 0 && (0..<6.5).contains(now - firstDeadline)
      && spare.isFinite && spare > 50
  }
}
