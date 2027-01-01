import DroneKit
import Foundation

/// Two checked centre lines to the pad at the current return bound.
/// The midpoints are at least a voxel apart even after charging both
/// boxes. The ends necessarily overlap. A withdrawal at either end
/// invalidates BOTH paths and must be reported to the guard.
struct RoomReturn {
  let home: Point
  let bend: Point
  let seconds: Double

  init?(from p: Point, home: Point, box: Point, map: Volume) {
    guard p.sane, home.sane, box.sane, box.min() > 0, box.max() < 10,
      map.clear(p, home, box) else { return nil }
    let d = home - p
    let width = max(box.x, box.z)
    let lateral = Point(-d.z, 0, d.x)
    let axis = lateral.length > 0.01 ? lateral / lateral.length : Point(1, 0, 0)
    // Separate on at least one grid axis, even on a diagonal.
    let side = axis * ((2 * width + Key.size) / max(abs(axis.x), abs(axis.z)))
    for v in [side, -side] {
      let mid = (p + home) / 2 + v
      if map.clear(p, mid, box), map.clear(mid, home, box) {
        self.home = home
        bend = mid
        seconds = FlightBudget.travel(from: p, path: [mid, home]) + FlightBudget.touchdown
        return
      }
    }
    return nil
  }

  func survivor(from p: Point, box: Point, map: Volume) -> [Point]? {
    if map.clear(p, home, box) { return [home] }
    if map.clear(p, bend, box), map.clear(bend, home, box) { return [bend, home] }
    return nil
  }
}
