import DroneKit
import DroneMission
import Foundation

/// A two-by-two window in G's measured grid. Each cell is priced as an
/// independent return trip. Never quote the cost of just one for a whole room.
struct Neighbour: MissionMap {
  var step: Double
  var cells: [MissionCell]

  static func nearby(_ map: some MissionMap, launch: SIMD3<Double>, leg: Int) -> [FoundArea] {
    let size = map.step
    guard size.isFinite, size > 0, !map.cells.isEmpty else { return [] }
    let tiles = Dictionary(grouping: map.cells) {
      SIMD3($0.x >> 1, $0.level, $0.z >> 1)
    }
    func distance(_ p: SIMD3<Int>) -> Double {
      hypot((Double(p.x) * 2 + 1) * size - launch.x, (Double(p.z) * 2 + 1) * size - launch.z)
    }
    let sorted = tiles.keys.sorted { a, b in
      (distance(a), a.y, a.z, a.x) < (distance(b), b.y, b.z, b.x)
    }
    // Work outward from the pad, on opposite sides on successive batteries.
    var found = [FoundArea]()
    for tile in sorted where found.count < 24 {
      let dx = (Double(tile.x) * 2 + 1) * size - launch.x
      let dz = (Double(tile.z) * 2 + 1) * size - launch.z
      let side = abs(dx) >= abs(dz) ? dx : dz
      if (side < 0) != (leg == 0) { continue }
      var discovery = AreaDiscovery()
      let patch = Neighbour(step: size, cells: tiles[tile]!)
      for item in discovery.discover(patch) {
        let a = item.area
        let named = AreaProposal(
          id: "zone-\(tile.x)-\(tile.y)-\(tile.z)-\(item.id)",
          name: a.name, source: a.source, outline: a.outline, error: a.error,
          floor: a.floor, ceiling: a.ceiling)
        found.append(
          FoundArea(
            area: named, kind: item.kind, coverage: item.coverage,
            batteryPercent: item.batteryPercent))
      }
    }
    return found
  }
}
