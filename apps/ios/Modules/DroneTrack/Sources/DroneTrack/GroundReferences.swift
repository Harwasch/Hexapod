import DroneKit
import Foundation

/// Keep a bounded set of independently ranged viewpoints. An inbound
/// exposure is eligible only after comparison to a spin or climb frame.
/// Never use an inbound reference to admit another inbound reference.
struct GroundReferences: Sendable {
  struct Entry: Sendable {
    let key: SpinScan.Keyframe
    let verified: LandingSurface?
  }
  private(set) var entries: [Entry] = []

  mutating func insert(_ key: SpinScan.Keyframe, verified: LandingSurface? = nil) {
    let camera = key.depth.camera
    let height = camera.position.y
    let down = -camera.padRotate([0, 0, -1]).y
    guard height.isFinite, down.isFinite else { return }
    let climb = verified == nil
    if let i = entries.firstIndex(where: {
      let old = $0.key.depth.camera
      return ($0.verified == nil) == climb && abs(old.position.y - height) < 0.18
        && abs((old.rotation * camera.rotation).sum()) > 0.999
    }) {
      // Keep the first trusted appearance. Repeating the same landing
      // pass must not silently update it to a changed floor.
      if !climb || entries[i].key.picture.time >= key.picture.time { return }
      entries.remove(at: i)
    }
    if entries.filter({ ($0.verified == nil) == climb }).count >= 6,
      let i = entries.firstIndex(where: { ($0.verified == nil) == climb })
    { entries.remove(at: i) }
    entries.append(Entry(key: key, verified: verified))
  }

  func closest(to camera: Pose, target: SIMD3<Double>, radius: Double,
    since start: Double, before time: Double) -> Entry?
  {
    func cost(_ item: Entry) -> Double {
      let old = item.key.depth.camera
      let d = old.position - camera.position
      return (d * d).sum() + 8 * (1 - abs((old.rotation * camera.rotation).sum()))
    }
    return entries.filter {
      guard $0.key.picture.time >= start, $0.key.picture.time < time,
        let bound = $0.key.depth.positionBound else { return false }
      if let area = $0.verified {
        let d = target - area.centre
        guard max(abs(d.x), abs(d.z)) + radius + bound <= area.halfWidth else { return false }
      }
      return true
    }.min { cost($0) < cost($1) }
  }
}
