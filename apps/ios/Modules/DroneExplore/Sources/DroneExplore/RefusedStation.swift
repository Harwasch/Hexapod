import DroneKit
import Foundation

/// Guard feedback is .blocked, not the detailed offline audit. Group by
/// actual wish at the same station. Neutral settling is not a successful
/// move. Never infer clearance or apply this policy to a mandatory return.
struct RefusedStation {
  private struct Attempt {
    let point: Point
    let axis: Point
    let pivot: Bool
  }
  private var pending: Attempt?
  private var previous: Attempt?
  private var recent = [(point: Point, until: Double)]()
  private var last = -Double.infinity

  mutating func sent(_ wish: FlightWish, goal: Point?) {
    pending = nil
    guard let goal, goal.sane, wish.velocity.sane, wish.turn.isFinite,
      wish.phase == .turn || wish.phase == .explore
    else { return }
    let speed = wish.velocity.length
    if speed > 0.001 {
      pending = Attempt(point: goal, axis: wish.velocity / speed, pivot: false)
    } else if wish.turn != 0 {
      pending = Attempt(point: goal, axis: Point(0, wish.turn > 0 ? 1 : -1, 0), pivot: true)
    }
  }

  mutating func observe(_ reason: FlightGuardCore.Reason, at now: Double) -> Bool {
    guard now.isFinite, now > last, let attempt = pending else { return false }
    last = now
    pending = nil
    guard reason == .blocked else {
      previous = nil
      return false
    }
    guard let old = previous, old.point == attempt.point, old.pivot == attempt.pivot,
      (old.axis * attempt.axis).sum() >= cos(0.25)
    else {
      previous = attempt
      return false
    }
    previous = nil
    recent.removeAll { now >= $0.until }
    recent.append((attempt.point, now + 18))
    return true
  }

  func excludes(_ p: Point, at now: Double) -> Bool {
    recent.contains { now < $0.until && ($0.point - p).length < Routes.spacing }
  }
}
