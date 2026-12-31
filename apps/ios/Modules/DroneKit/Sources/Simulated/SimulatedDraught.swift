import DroneKit
import Foundation

/// Simulated crosswind in +X, with a spatial step at the doorway and an
/// optional second edge in time. Inputs are air velocities, in m/s.
public struct SimulatedDraught: Sendable {
  let k, near, far, plane, balanced, reverseAt, duration: Double

  public init(k: Double = 1, near: Double = 0.45, far: Double = 0.45,
    plane: Double = 0, balanced: Double = 0, reverseAt: Double = .infinity,
    duration: Double = .infinity) {
    self.k = k.isFinite && k >= 0 ? k : Draught.upper
    self.near = near.isFinite ? near : Draught.airSpeed
    self.far = far.isFinite ? far : Draught.airSpeed
    self.plane = plane.isFinite ? plane : 0
    self.balanced = balanced.isFinite ? balanced : 0
    self.reverseAt = reverseAt
    self.duration = duration
  }

  package func change(z: Double, elapsed: Double) -> Double {
    guard elapsed <= duration else { return 0 }
    let wind = z < plane ? far : near
    return (elapsed < reverseAt ? wind : -wind) - balanced
  }
}

/// Delayed feed-forward on the perturbation, independent of the stick
/// velocity loop. Split steps at the actual delayed edge, even off-grid.
struct GustResponse {
  var delay = StationHold.response
  var authority = StationHold.authority
  private(set) var velocity = 0.0
  private var time = 0.0
  private var last = 0.0
  private var delayed = 0.0
  private var pending: [(time: Double, value: Double)] = []

  mutating func advance(wind: Double, k: Double, failed: Bool, dt: Double) -> Double {
    if wind != last {
      pending.append((time + delay, wind))
      last = wind
    }
    let end = time + dt
    var distance = 0.0
    while time < end {
      while let edge = pending.first, edge.time <= time {
        delayed = pending.removeFirst().value
      }
      let next = min(end, pending.first?.time ?? end)
      let brake = min(0.9, max(-0.9, -velocity / 0.22))
      let answer = failed ? brake : min(authority, max(-authority, -k * delayed))
      let step = Draught.change(speed: velocity, wind: wind, k: k,
        control: answer, dt: next - time)
      time = next
      velocity = step.speed
      distance += step.distance
    }
    return distance
  }
}
