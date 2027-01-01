import DroneKit
import Foundation

/// Assumed horizontal slip the controller did not cancel, in m/s in
/// the spin frame. An aircraft disturbance, never a wind observation.
public struct ResidualDraught: Sendable {
  private let speed, start: Double
  private let gust, period: Double?
  private var direction: V?
  public private(set) var rate = SIMD3<Double>.zero
  public private(set) var displacement = SIMD3<Double>.zero

  /// Seconds on the aircraft clock. Heading is clockwise from -Z.
  /// No heading freezes the nearest wall direction at onset.
  public init(
    speed: Double, start: Double, degrees: Double? = nil,
    gust: Double? = nil, period: Double? = nil
  ) throws {
    guard speed > 0, speed <= 0.45, start.isFinite, start >= 0,
      gust == nil || period == nil, (gust ?? 1) > 0, (gust ?? 1).isFinite,
      (period ?? 1) >= 0.1, (period ?? 1).isFinite, abs(degrees ?? 0) <= 360
    else { throw DroneFailure.refused("Invalid residual draught") }
    self.speed = speed
    self.start = start
    self.gust = gust
    self.period = period
    if let degrees {
      let yaw = degrees * .pi / 180
      direction = V(sin(yaw), 0, -cos(yaw))
    }
  }

  private func nearestWall(_ p: V, _ boxes: [SimBox]) -> V {
    var distance = Double.infinity
    var unit = V.zero
    // Home structural panels and yard fences. Ignore the floor, ceiling,
    // lintels, steps and furniture. Ties keep the first panel in scene order.
    for box in boxes where box.structural && box.high.y - box.low.y >= 1.5 {
      var delta = p.clamped(lowerBound: box.low, upperBound: box.high) - p
      delta.y = 0
      let d = hypot(delta.x, delta.z)
      if d > 0 && d < distance {
        distance = d
        unit = delta / d
      }
    }
    return unit
  }

  /// Exact integral, including a gust starting or ending inside a physics step.
  @discardableResult
  mutating func advance(
    from a: Double, to b: Double, at p: V, travel: V = .zero, boxes: [SimBox]
  ) -> V {
    guard b >= start else { return .zero }
    // The undisturbed swept segment is linear over this integration step.
    let onset = a < start ? p + travel * ((start - a) / (b - a)) : p
    let axis = direction ?? nearestWall(onset, boxes)
    direction = axis
    let t = b - start
    let u = max(0, a - start)
    let delta: V
    if let period {
      let w = 2 * Double.pi / period
      rate = axis * (speed * sin(w * t))
      delta = axis * (speed * (cos(w * u) - cos(w * t)) / w)
    } else {
      let end = gust ?? .infinity
      rate = t < end ? axis * speed : .zero
      delta = axis * (speed * (min(end, t) - min(end, u)))
    }
    displacement += delta
    return delta
  }

  mutating func stop() { rate = .zero }
}
