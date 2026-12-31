import DroneKit
import Foundation

struct MotionCounts: Codable, Equatable {
  var goalChanges = 0, stationChanges = 0, reversals = 0, turns = 0, movingTurns = 0, actions = 0
  var flown = 0.0, requested = 0.0
}

/// Count turns by sample for comparison with F. An action is one continuous
/// run of movement or turning, even if both happen in the same picture.
struct MotionCounter {
  var counts = MotionCounts()
  private var previous: P?
  private var goal: P?
  private var recovering = false
  private var pitch: Double?
  private var direction = 0
  private var active = false

  mutating func record(
    _ wish: FlightWish, goal next: P?, seekingLock: Bool = false, at p: P, dt: Double
  ) {
    if let previous { counts.flown += (p - previous).norm }
    previous = p
    if let next, wish.phase != .hover, wish.phase != .land {
      if let goal {
        if next != goal { counts.stationChanges += 1 }
        if next != goal || recovering != seekingLock { counts.goalChanges += 1 }
      }
      goal = next
      recovering = seekingLock
    }
    if let requested = wish.gimbalPitch {
      let delta = requested - (pitch ?? requested)
      if abs(delta) >= Double.pi / 180 {
        let sign = delta > 0 ? 1 : -1
        if direction == -sign { counts.reversals += 1 }
        direction = sign
        pitch = requested
      } else if pitch == nil {
        pitch = requested
      }
    }
    let moving = wish.velocity.norm > 0.001
    let turning = abs(wish.turn) > 0.001
    if turning { counts.turns += 1 }
    if moving && turning { counts.movingTurns += 1 }
    if !active && (moving || turning) { counts.actions += 1 }
    active = moving || turning
    counts.requested += wish.velocity.norm * dt
  }
}
