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
