import Foundation

/// The controller rounds components on a fixed forward/right/down grid,
/// before rotating them into the body frame. A diagonal at low speed can
/// alternate between three different reported directions within one leg.
struct ControllerLeg {
  private var node: Point?
  private var direction = Point.zero
  private var last = -Double.infinity
  private var speed = 0.0

  /// Only suggest a bend. The caller prices the detour and proves the
  /// route again, then checks the actual measured velocities and stop.
  mutating func velocity(
    from p: Point, to goal: Point, poseYaw: Double, packetYaw: Double,
    picture: Double, limit: Double, fits: (Point) -> Bool
  ) -> Point? {
    guard p.sane, goal.sane, poseYaw.isFinite, packetYaw.isFinite,
      limit.isFinite, limit > 0, picture.isFinite, picture > last
    else { return nil }
    let offset = poseYaw - packetYaw
    guard offset.isFinite else { return nil }
    let right = Point(cos(offset), 0, sin(offset))
    let back = Point(-right.z, 0, right.x)
    let delta = goal - p
    let elapsed = picture - last
    last = picture
    // Keep the current component even when another becomes longer.
    // Recalculate its bearing from each pair of headings. A new waypoint,
    // a long gap or a large change of heading cancels the preference.
    let keep = node == goal && elapsed <= 0.25
    var choices = [(axis: Point, length: Double, same: Bool)]()
    for axis in [right, back, Point(0, 1, 0)] {
      let projection = (delta * axis).sum()
      // Finish inside the normal 10.5 cm waypoint tolerance. Small
      // remaining components are better handled by direct guidance.
      guard abs(projection) > 0.07 else { continue }
      let signed = projection > 0 ? axis : -axis
      choices.append((signed, abs(projection), keep && (signed * direction).sum() >= cos(0.1)))
    }
    choices.sort { a, b in a.same == b.same ? a.length > b.length : a.same }
    for choice in choices where fits(p + choice.axis * choice.length) {
      node = goal
      direction = choice.axis
      // Start within the first two nonzero bins. Ramp at most one
      // decimetre/s per 100 ms and taper on the remaining component.
      let ramp = choice.same ? speed + min(0.15, elapsed) : 0.15
      speed = min(limit, ramp, 1.45 * choice.length)
      return direction * speed
    }
    node = nil
    return nil
  }
}
