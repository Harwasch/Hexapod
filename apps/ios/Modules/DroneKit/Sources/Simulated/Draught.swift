import DroneKit
import Foundation

extension SimulatedWorld {
  /// Controlled doorway experiment on the simulation clock, in world axes.
  /// The room has no background wind or positioning jitter in this mode.
  /// An explicitly injected gust and the aircraft's own wash remain separate.
  public func withDoorwayDraught(
    startingAt time: Double, velocity: SIMD3<Double> = [0.45, 0, 0]
  ) throws -> Self {
    guard time.isFinite, time >= 0, (velocity * velocity).sum() <= 0.45 * 0.45,
      let door = doorway, openDoor(at: door)
    else { throw DroneFailure.refused("Draught requires an open doorway and a valid air speed") }
    var result = self
    result.draught = (time, velocity)
    return result
  }

  private func openDoor(at p: V) -> Bool {
    !boxes.dropFirst().contains { $0.intersects(from: p, to: p - V(0, 0, 0.12)) }
  }

  /// The jet occupies the wall thickness. A closed door cuts it off.
  public func doorwayDraught(at p: SIMD3<Double>, time: Double) -> SIMD3<Double> {
    guard let draught, time.isFinite, time >= draught.start, let door = doorway else {
      return .zero
    }
    let barn = home == Site.barn.rawValue
    guard abs(p.x - door.x) < (barn ? 1.25 : 0.73),
      p.y > 0, p.y < (barn ? 2.65 : 2.24),
      p.z >= door.z - 0.12, p.z <= door.z, openDoor(at: door)
    else { return .zero }
    return draught.velocity
  }

  /// Assumed residual velocity from rotor wash, not a hardware calibration.
  /// Use centre separation, like A's wash proof. A nearby face contributes
  /// 0.25/s times its penetration into the 47 cm neighbourhood. The combined
  /// response cannot exceed the nearest face's allowance, even in a corner.
  public func rotorWash(at p: SIMD3<Double>) -> SIMD3<Double> {
    let up = V(-slope, 1, 0) / hypot(1, slope)
    var sum = V.zero
    let onset = Trial.value("wall_onset")
    var peak = 0.0
    func add(_ delta: V) {
      let square = (delta * delta).sum()
      guard square > 0, square < onset * onset else { return }
      let d = sqrt(square)
      let speed = (onset - d) * Trial.value("wall_gain")
      peak = max(peak, speed)
      sum += (delta / d) * speed
    }
    add(up * max(0, (p * up).sum()))
    for box in boxes.dropFirst() {
      add(p - p.clamped(lowerBound: box.low, upperBound: box.high))
    }
    let length = sqrt((sum * sum).sum())
    return length > peak ? (sum / length) * peak : sum
  }
}
