import DroneKit
import Foundation

/// A short translation while the camera looks down. Never rely on a
/// spin scan, displacement inferred from a command or time spent yawing.
struct PadPass {
  private(set) var active = false
  private(set) var final = false
  private var armed = true
  private var lastStation = -1
  private var end = 0.0
  private var side = Point.zero
  private var crossed = false
  private var lower: Point?
  private var lastStep = -Double.infinity
  var pitch: Double { final ? -1.48 : -0.72 }

  mutating func rearm(away: Double, station: Int) {
    if !active && away > 1 && station > lastStation {
      lastStation = station
      armed = true
    }
  }

  mutating func start(at now: Double, position p: Point, home: Point, yaw: Double, final: Bool)
    -> Bool
  {
    guard now.isFinite, yaw.isFinite, p.sane, home.sane else { return false }
    if active && self.final == final { return true }
    guard final || (armed && !active && (p - home).length < 0.20) else { return false }
    self.final = final
    active = true
    armed = false
    end = now + (final ? 14 : 8)
    crossed = false
    lower = nil
    side = Point(cos(yaw), 0, sin(yaw))
    return true
  }

  mutating func look(
    from p: Point, home: Point, map: Volume, box: Point, now: Double, measuredPitch: Double
  ) -> FlightWish {
    let hold = FlightWish(phase: .hover, gimbalPitch: pitch)
    guard active, !expired(at: now), measuredPitch < (final ? -0.65 : -0.30) else { return hold }
    var target = destination(at: now, position: p, home: home)
    let centre = Point(home.x, p.y, home.z)
    if final && end - now > 3 && measuredPitch < -1.15 && (p - centre).length < 0.09 {
      if let goal = lower, goal.y >= p.y - 0.025 { lower = nil }
      if lower == nil, let stamp = map.support[Key(p).column]?.seen, stamp > lastStep,
        let q = map.sampleLower(from: p, box: box, now: now)
      {
        lower = q
        lastStep = stamp
      }
      if let q = lower, (0...0.4).contains(now - lastStep) {
        target = Point(p.x, q.y, p.z)
      } else {
        lower = nil
      }
    }
    let d = target - p
    guard d.length > 0.03, map.clear(p, target, box), map.clear(target, centre, box) else {
      return hold
    }
    return FlightWish(
      phase: final ? .goHome : .explore, velocity: d * min(1.6, 0.23 / d.length), gimbalPitch: pitch
    )
  }

  mutating func finish() { active = false }
  func expired(at now: Double) -> Bool { active && now >= end }

  mutating func destination(at now: Double, position p: Point, home: Point) -> Point {
    let centre = Point(home.x, p.y, home.z)
    // On the final pass a depth update can close the last few
    // centimetres above the pad. Keep both ends inside its arrival
    // radius. Use the longer baseline on the outbound sample.
    let extent = final ? 0.08 : 0.24
    if ((p - centre) * side).sum() >= extent * 0.75 { crossed = true }
    guard active, now.isFinite, end - now > 2, (p - centre).length < (final ? 0.10 : 0.4)
    else { return centre }
    return centre + side * (crossed ? -extent : extent)
  }
}

extension Support {
  /// Only consecutive, independently timed direct returns can corroborate
  /// one another. Keep the earlier time and the entire vertical interval.
  /// A disagreement discards history rather than averaging away a change.
  func paired(with prior: Support?) -> Support {
    guard let prior, count == 1, prior.count == 1, prior.seen >= 0,
      seen > prior.seen, seen - prior.seen <= 0.4, error <= 0.05, prior.error <= 0.05,
      abs(height - prior.height) <= min(0.04, error + prior.error)
    else { return self }
    var result = prior
    result.add(height, sigma: error)
    return result
  }
}

extension Volume {
  /// A navigation step for a closer picture. It cannot clear the landing
  /// footprint and the lower target still requires the entire swept proof.
  func sampleLower(from p: Point, box: Point, now: Double) -> Point? {
    guard p.sane, box.sane, box.min() > 0, let floor = terrain[Key(p).column],
      let live = support[Key(p).column], live.seen >= 0, (0...0.4).contains(now - live.seen),
      abs(live.height - floor) <= 0.04, live.high - live.low <= 0.04,
      p.y - floor > 1.0
    else { return nil }
    let lower = Point(p.x, max(floor + 0.94, p.y - 0.12), p.z)
    guard clear(p, lower, box), clear(lower, p, box) else { return nil }
    return lower
  }
}

/// Once a landing request is latched, a failed diversion can strand
/// the aircraft in a neutral hold until reserve. If the approach stalls
/// with a good fix and a clear short route, use the remaining light for
/// a fresh quarter turn and a new route search. At most one revolution.
struct ReturnLooks {
  private var sectors = 0

  mutating func take(
    pose: PoseEstimate, home: Point, map: Volume, box: Point, spare: Double
  ) -> Bool {
    guard sectors < 4, spare.isFinite, spare > 100, pose.source == .camera, pose.usableLock,
      pose.camera?.sane == true, pose.confidence >= 0.75, pose.error <= 0.08,
      let p = pose.body?.position, (p - home).length < 0.8,
      map.clear(p, home, box), map.clear(home, p, box)
    else { return false }
    sectors += 1
    return true
  }
}
