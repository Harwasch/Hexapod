import DroneKit
import DroneSimulated
import Foundation

/// Runs solely on the scorer side. At the ordinary 4 Hz scoring instants,
/// replay the same judges using only sharp frames. Total speed bounds the
/// lateral component. Quaternions include the gimbal and body rotation.
final class SharpJudge {
  private var last: (time: Double, camera: Pose)?
  private var surface: Surface?
  private var room: RoomCoverage?
  private var frames = 0
  private var blurred = 0

  func sample(_ e: Exposure, tick: Int, scoring: Bool, original: Surface?, footprint: RoomCoverage?)
  {
    defer { last = (e.time, e.camera) }
    if surface == nil {
      surface = original
      room = footprint
    }
    guard scoring, let last, e.time > last.time else { return }
    let dot = abs((last.camera.rotation * e.camera.rotation).sum())
    let rate = 2 * acos(min(1, dot)) / (e.time - last.time)
    let pixels = 3840 * SimulatedWorld.lens.fx / 120 * (e.velocity.norm / 0.5 + rate)
    frames += 1
    if pixels.isFinite && pixels <= 1 {
      surface?.observe(e)
      room?.observe(e)
    } else {
      blurred += 1
    }
    print(
      "ROOM_SHARP", tick, frames, blurred, pixels, surface?.coverage ?? 0, room?.score.close ?? 0)
  }
}
