import DroneKit
import Foundation

/// Keep a bounded set of independently ranged viewpoints. An inbound
/// exposure is eligible only after comparison to a spin or climb frame.
/// Never use an inbound reference to admit another inbound reference.
struct GroundReferences: Sendable {
  struct Entry: Sendable {
    let picture: CameraFrame
    let camera: Pose
    let bound: Double
    let depth: DepthView?
    let verified: LandingSurface?
  }
  private(set) var entries: [Entry] = []

  mutating func insert(_ key: SpinScan.Keyframe, verified: LandingSurface? = nil) {
    guard let bound = key.depth.positionBound else { return }
    insert(Entry(picture: key.picture, camera: key.depth.camera, bound: bound,
      depth: key.depth, verified: verified))
  }

  mutating func insert(_ item: Entry) {
    let camera = item.camera
    let height = camera.position.y
    let down = -camera.padRotate([0, 0, -1]).y
    guard height.isFinite, down.isFinite else { return }
    let climb = item.verified == nil
    if let i = entries.firstIndex(where: {
      let old = $0.camera
      return ($0.verified == nil) == climb && abs(old.position.y - height) < 0.18
        && abs((old.rotation * camera.rotation).sum()) > 0.999
    }) {
      // Keep the first trusted appearance. Repeating the same landing
      // pass must not silently update it to a changed floor.
      if !climb || entries[i].picture.time >= item.picture.time { return }
      entries.remove(at: i)
    }
    if entries.filter({ ($0.verified == nil) == climb }).count >= 6,
      let i = entries.firstIndex(where: { ($0.verified == nil) == climb })
    { entries.remove(at: i) }
    entries.append(item)
  }

  func closest(to camera: Pose, target: SIMD3<Double>, radius: Double,
    since start: Double, before time: Double) -> Entry?
  {
    func cost(_ item: Entry) -> Double {
      let old = item.camera
      let d = old.position - camera.position
      return (d * d).sum() + 8 * (1 - abs((old.rotation * camera.rotation).sum()))
    }
    return entries.filter {
      guard $0.picture.time >= start, $0.picture.time < time else { return false }
      if let area = $0.verified {
        let d = target - area.centre
        guard max(abs(d.x), abs(d.z)) + radius + $0.bound <= area.halfWidth else { return false }
      }
      return true
    }.min {
      if ($0.depth == nil) != ($1.depth == nil) { return $0.depth == nil }
      if ($0.verified == nil) != ($1.verified == nil) { return $0.verified == nil }
      return cost($0) < cost($1)
    }
  }
}
