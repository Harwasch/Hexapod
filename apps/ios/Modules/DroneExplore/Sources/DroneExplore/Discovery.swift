import DroneKit
import DroneMission
import Foundation

/// Physical observations for area discovery, including gaps at the edge of
/// permission. This is a description of the scene, never flight authority.
public struct ExplorationMap: MissionMap, Sendable {
  public let step = Key.size * 2
  public let cells: [MissionCell]
}

/// What an area takes from the battery, from finished flights in the simulator. The cells of an area
/// add up, so each pays only for its own piece of floor. The way there and back is paid once.
private enum Cost {
  /// Homes 0, 3 and 4 took 260 to 430 s for the floor their map leaves the drone.
  static let closeUp = 24.0
  /// The factory battery covered 2,275 m² from above, and 767 m² of it close by, in 576 s.
  static let overview = 576.0 / 2275
  static let strips = 576.0 / 767

  static func percent(_ seconds: Double, _ profile: DroneProfile) -> Double {
    min(100, 100 * seconds / max(1, profile.flightSeconds))
  }
}

extension Survey {
  func topView(profile: DroneProfile) -> ExplorationMap {
    let step = Key.size * 2
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z) + 0.13
    let margin = Int32(ceil(radius / Key.size))
    let vertical = profile.halfExtents.y + 0.13
    // From the middle of the two voxels. Asking for room around all of the cell closed doorways of
    // 1.46 m that the drone flies through.
    func reach(_ k: Int32) -> ClosedRange<Int32> { (k + 1 - margin)...(k + margin) }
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
          footprint: for u in reach(x) {
            for v in reach(z) where volume.state(Key(u, y, v)) != .free {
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
            coverage: quality,
            batteryPercent: Cost.percent(Cost.closeUp * step * step * (1 - quality), profile),
            travelPercent: Cost.percent(2 * distance / 0.22, profile)))
      }
    }
    return ExplorationMap(cells: cells)
  }
}

extension SurveyGrid {
  /// Expose the same continuously measured layer used in the long-range
  /// swept test. An unknown column cannot bridge two known rooms.
  func topView(volume: Volume, profile: DroneProfile, detail: Detail) -> ExplorationMap {
    guard !failed else { return ExplorationMap(cells: []) }
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z) + 0.13
    let h = profile.halfExtents.y + 0.13
    let margin = Int(ceil(radius / Self.cell))
    let pace = volume.mission?.detail == .overview ? Cost.overview : Cost.strips
    let samples = volume.mission?.detail == .overview ? detail.overview : detail.close
    var cells = [MissionCell]()
    for key in columns.keys.sorted() {
      let x = Int(key >> 32)
      let z = Int(Int32(truncatingIfNeeded: key))
      let column = columns[key]!
      var mask = column.open & ~column.blocked
      guard mask != 0 else { continue }
      footprint: for a in (x - margin)...(x + margin) {
        for b in (z - margin)...(z + margin) {
          guard let neighbour = columns[Self.id(a, b)] else {
            mask = 0
            break footprint
          }
          mask &= neighbour.open & ~neighbour.blocked
        }
      }
      let p = Flat(Double(x) + 0.5, Double(z) + 0.5) * Self.cell
      let score = samples[Detail.index(p)]?.covered == true ? 1.0 : 0.0
      let delta = p - volume.launch.flat
      let distance = (delta * delta).sum().squareRoot()
      var levelsSeen = Set<Int>()
      while mask != 0 {
        let from = mask.trailingZeroBitCount
        let end = from + (~(mask >> from)).trailingZeroBitCount
        mask &= UInt64.max << end
        let lower = base + Double(from) * Self.cell + h
        let upper = min(volume.space.ceiling, base + Double(end) * Self.cell) - h
        let level = Int(floor((lower - volume.launch.y) / 3 + 0.25))
        guard lower < upper,
          volume.evidence.intact(
            from: Point(p.x - radius, lower - h, p.y - radius),
            to: Point(p.x + radius, upper + h, p.y + radius)),
          levelsSeen.insert(level).inserted
        else { continue }
        cells.append(
          MissionCell(
            x: x, z: z, level: level, lower: lower, upper: upper,
            roof: (column.blocked >> end) != 0, coverage: score,
            batteryPercent: Cost.percent(pace * Self.cell * Self.cell * (1 - score), profile),
            travelPercent: Cost.percent(2 * distance / 0.5, profile)))
      }
    }
    return ExplorationMap(cells: cells)
  }
}
