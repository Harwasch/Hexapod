import DroneKit
import Foundation

/// A planning threshold supplied by the tracker team. Nil disables the
/// experiment. Image occupancy is a proxy, never navigation evidence.
public struct TrackerOverlap: Sendable {
  let minimumShare: Double

  public init?(minimumShare: Double) {
    guard minimumShare > 0, minimumShare <= 1 else { return nil }
    self.minimumShare = minimumShare
  }

  /// Count the same projected points at both ends. A dense but completely
  /// different wall cannot satisfy continuity. Count at most one per cell.
  func keeps(_ a: TrackedView, _ b: TrackedView, field: LandmarkField, lens: Lens,
    fromRoom: Passage? = nil) -> Bool
  {
    func known(_ origin: Point) -> Bool {
      guard let fromRoom else { return true }
      return fromRoom.beyond(origin) < 0
    }
    let before = field.visible(from: a.position, yaw: a.yaw, pitch: a.pitch,
      lens: lens, observedFrom: known)
    guard before.established else { return false }
    let right = Point(cos(b.yaw), 0, sin(b.yaw))
    let front = Point(sin(b.yaw) * cos(b.pitch), sin(b.pitch), -cos(b.yaw) * cos(b.pitch))
    let up = right.cross(front)
    let common = field.visible(from: a.position, yaw: a.yaw, pitch: a.pitch,
      lens: lens, observedFrom: known, include: { sample in
        let d = sample - b.position
        let z = (front * d).sum()
        guard (0.25...35).contains(z) else { return false }
        let u = lens.cx + lens.fx * (right * d).sum() / z
        let v = lens.cy - lens.fy * (up * d).sum() / z
        return (0..<1).contains(u) && (0..<1).contains(v)
      })
    guard common.established, Double(common.count) >= minimumShare * Double(before.count)
    else { return false }
    let after = field.visible(from: b.position, yaw: b.yaw, pitch: b.pitch,
      lens: lens, observedFrom: known)
    return after.established
  }

  func permits(_ request: FlightWish, camera: Pose, field: LandmarkField, lens: Lens) -> Bool {
    let view = TrackedView(camera)
    for t in [0.25, 0.5] {
      let next = TrackedView(position: view.position + t * request.velocity,
        yaw: view.yaw + t * request.turn, pitch: request.gimbalPitch ?? view.pitch)
      if !keeps(view, next, field: field, lens: lens) { return false }
    }
    return true
  }
}

struct TrackedView {
  var position: Point
  var yaw, pitch: Double
  init(position: Point, yaw: Double, pitch: Double) {
    self.position = position
    self.yaw = yaw
    self.pitch = pitch
  }
  init(_ camera: Pose) {
    position = camera.position
    yaw = camera.yaw
    pitch = asin(max(-1, min(1, camera.rotate([0,0,-1]).y)))
  }
}
