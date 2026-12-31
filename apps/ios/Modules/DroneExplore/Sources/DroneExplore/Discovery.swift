import DroneKit
import DroneMission
import Foundation

/// Physical observations for area discovery, including gaps at the edge of
/// permission. This is a description of the scene, never flight authority.
public struct ExplorationMap: MissionMap, Sendable {
  public let step = Key.size * 2
  public let cells: [MissionCell]
}

extension Survey {
  func topView(profile: DroneProfile) -> ExplorationMap {
    let step = Key.size * 2
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z) + 0.13
    let margin = Int32(ceil(radius / Key.size))
    let vertical = profile.halfExtents.y + 0.13
    func grid(_ k: Key) -> Key { Key(k.x >> 1, 0, k.z >> 1) }
    var records: [Key: (seen: Int, total: Int)] = [:]
    for (k, s) in sightings {
      let id = grid(k)
      records[id, default: (0, 0)].total += 1
      if s.covered { records[id, default: (0, 0)].seen += 1 }
    }
    var cells = [MissionCell]()
    for column in Set(volume.allowed.keys.map(grid)).sorted() {
      let x = column.x * 2
      let z = column.z * 2
      let centre = Point(
        (Double(column.x) + 0.5) * step, volume.launch.y, (Double(column.z) + 0.5) * step)
      let distance = (centre - volume.launch).length
      let percent = (50 + 2 * distance / 0.22) * 100 / profile.flightSeconds
      let minY = Key(Point(0, volume.space.floor, 0)).y
      let maxY = Key(Point(0, volume.space.ceiling, 0)).y
      let count = records[column]
      let quality = Double(count?.seen ?? 0) / Double(count?.total ?? 1)
      var bottom: Int32?
      var intervals = [(Int32, Int32)]()
      var highest: Int32?
      // A whole column must be observed across the footprint. Don't
      // interpolate one free sample across a vertical gap.
      for y in minY...maxY {
        let state = volume.state(Key(x, y, z))
        if state == .solid { highest = y }
        var open = state == .free
        if open {
          footprint: for u in (x - margin)...(x + 1 + margin) {
            for v in (z - margin)...(z + 1 + margin) where volume.state(Key(u, y, v)) != .free {
              open = false
              break footprint
            }
          }
        }
        if open {
          bottom = bottom ?? y
        } else if let start = bottom {
          intervals.append((start, y))
          bottom = nil
        }
      }
      if let bottom { intervals.append((bottom, maxY + 1)) }
      var used = Set<Int>()
      for (lo, hi) in intervals {
        let lower = max(volume.space.floor, Double(lo) * Key.size) + vertical
        let upper = min(volume.space.ceiling, Double(hi) * Key.size) - vertical
        guard lower < upper else { continue }
        let level = Int(floor((lower - volume.launch.y) / 3.0 + 0.25))
        guard used.insert(level).inserted else { continue }
        cells.append(
          MissionCell(
            x: Int(column.x), z: Int(column.z), level: level,
            lower: lower, upper: upper, roof: (highest ?? .min) >= hi,
            coverage: quality, batteryPercent: min(100, percent)))
      }
    }
    return ExplorationMap(cells: cells)
  }
}
