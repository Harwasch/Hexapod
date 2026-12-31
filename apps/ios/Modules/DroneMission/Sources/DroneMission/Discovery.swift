import DroneKit
import Foundation

/// Sparse top view from the voxel map. One cell per proven free vertical interval
/// on each storey. Coordinates are fixed across snapshots, never viewport relative.
/// Omit unknown, occupied and unmeasured cells. lower/upper bound usable centre Y.
public protocol MissionMap {
  var step: Double { get }
  var cells: [MissionCell] { get }
}

public struct MissionCell: Sendable {
  public enum Passage: String, Sendable { case doorway, gate, gap }
  public let x, z, level: Int
  public let lower, upper, coverage, batteryPercent: Double
  public let roof: Bool
  public let passage: Passage?
  public init(x: Int, z: Int, level: Int = 0, lower: Double, upper: Double,
    roof: Bool, coverage: Double, batteryPercent: Double, passage: Passage? = nil)
  {
    (self.x, self.z, self.level, self.lower, self.upper) = (x, z, level, lower, upper)
    (self.roof, self.coverage, self.batteryPercent, self.passage) = (roof, coverage, batteryPercent, passage)
  }
}

/// Reuse per spin frame. Match by overlap, largest first, so growing a room to
/// the left doesn't rename it. An ID never authorizes its new geometry.
public struct AreaDiscovery: Sendable {
  private typealias Grid = SIMD3<Int>
  private static let offsets: [Grid] = [[1,0,0], [0,0,1], [-1,0,0], [0,0,-1]]
  private var previous: [Grid: String] = [:]
  private var serial = 0
  private var scale: Double?
  public init() {}

  public mutating func discover(_ map: some MissionMap) -> [FoundArea] {
    let step = map.step
    guard step.isFinite, step > 0, scale == nil || step == scale else { return [] }
    var grid = [Grid: MissionCell]()
    for cell in map.cells {
      let p = Grid(cell.x, cell.level, cell.z)
      guard (-1_000_000...1_000_000).contains(p.x), (-1_000_000...1_000_000).contains(p.z),
        cell.lower.isFinite, cell.upper.isFinite, cell.lower < cell.upper,
        (0...1).contains(cell.coverage), (0...100).contains(cell.batteryPercent),
        grid.updateValue(cell, forKey: p) == nil else { return [] }
    }
    scale = step
    let offsets = Self.offsets
    var portals: [Grid: MissionCell.Passage] = [:]
    for (p, cell) in grid {
      if let passage = cell.passage { portals[p] = passage; continue }
      // A one-cell neck between two wider spaces. A long corridor stays a room.
      for i in 0...1 {
        let axis = offsets[i], side = offsets[1-i]
        let a = p &+ axis, b = p &- axis
        if grid[a] != nil && grid[b] != nil && grid[p &+ side] == nil && grid[p &- side] == nil
          && (grid[a &+ side] != nil || grid[a &- side] != nil)
          && (grid[b &+ side] != nil || grid[b &- side] != nil)
        {
          portals[p] = cell.roof ? .doorway : .gap
        }
      }
    }

    var remaining = Set(grid.keys).subtracting(portals.keys)
    var parts: [[Grid]] = []
    for start in remaining.sorted(by: before) where remaining.remove(start) != nil {
      var queue = [start], index = 0
      while index < queue.count {
        let p = queue[index], cell = grid[p]!
        index += 1
        for d in offsets {
          let n = p &+ d
          if let next = grid[n], next.roof == cell.roof,
            next.lower < cell.upper, cell.lower < next.upper, remaining.remove(n) != nil
          { queue.append(n) }
        }
      }
      let lower = queue.map { grid[$0]!.lower }.max()!
      let upper = queue.map { grid[$0]!.upper }.min()!
      if lower < upper, let ring = contour(Set(queue), step: step), ring.count <= 512 {
        parts.append(queue)
      } else {
        parts.append(contentsOf: rectangles(queue, grid))
      }
    }
    var next: [Grid: String] = [:], used = Set<String>(), result: [FoundArea] = []
    parts.sort { $0.count == $1.count ? before($0[0], $1[0]) : $0.count > $1.count }
    for part in parts {
      let start = part[0], roof = grid[start]!.roof
      var matches = [String: Int]()
      var kinds = Set<MissionCell.Passage>()
      var exterior = false
      var lower = -Double.infinity, upper = Double.infinity, cost = 0.0, coverage = 0.0
      for p in part {
        let cell = grid[p]!
        lower = max(lower, cell.lower)
        upper = min(upper, cell.upper)
        cost += cell.batteryPercent
        coverage += cell.coverage
        if let id = previous[p], !used.contains(id) { matches[id, default: 0] += 1 }
        for d in offsets {
          let n = p &+ d
          if let portal = portals[n] { kinds.insert(portal) }
          if grid[n]?.roof == false { exterior = true }
        }
      }
      let id: String
      if let match = matches.sorted(by: {
        $0.value == $1.value ? $0.key < $1.key : $0.value > $1.value
      }).first { id = match.key }
      else { serial += 1; id = "area-\(serial)" }
      used.insert(id)
      for p in part { next[p] = id }
      let kind: FoundArea.Kind
      if start.y != 0 { kind = .level }
      else if roof && exterior { kind = .building }
      else if kinds.contains(.gate) { kind = .gate }
      else if kinds.contains(.doorway) { kind = .doorway }
      else if kinds.contains(.gap) { kind = .gap }
      else { kind = roof ? .room : .ground }
      guard lower < upper, let outline = contour(Set(part), step: step) else { continue }
      let area = AreaProposal(id: id, name: kind.rawValue.capitalized, source: .found,
        outline: outline, error: step / 2, floor: lower, ceiling: upper)
      if area.isValid {
        result.append(FoundArea(area: area, kind: kind, coverage: coverage / Double(part.count),
          batteryPercent: min(100, cost)))
      }
    }
    previous = next
    return result
  }

  private func before(_ a: Grid, _ b: Grid) -> Bool { (a.y,a.z,a.x) < (b.y,b.z,b.x) }

  /// A courtyard around an unknown island, or a hillside without a common
  /// vertical interval, needs multiple targets. Grow disjoint rectangles only
  /// through measured cells with a shared centre height.
  private func rectangles(_ part: [Grid], _ grid: [Grid: MissionCell]) -> [[Grid]] {
    var remaining = Set(part), pieces: [[Grid]] = []
    for start in part.sorted(by: before) where remaining.contains(start) {
      var lower = grid[start]!.lower, upper = grid[start]!.upper
      var row = [start]
      var right = start &+ Self.offsets[0]
      while remaining.contains(right), let cell = grid[right],
        cell.lower < upper && cell.upper > lower
      {
        lower = max(lower, cell.lower)
        upper = min(upper, cell.upper)
        row.append(right)
        right = right &+ Self.offsets[0]
      }
      var piece = row
      remaining.subtract(row)
      while true {
        row = row.map { $0 &+ Self.offsets[1] }
        guard row.allSatisfy(remaining.contains) else { break }
        for p in row {
          lower = max(lower, grid[p]!.lower)
          upper = min(upper, grid[p]!.upper)
        }
        guard lower < upper else { break }
        piece.append(contentsOf: row)
        remaining.subtract(row)
      }
      pieces.append(piece)
    }
    return pieces
  }

  /// Walk exposed cell edges. Never bridge holes, diagonal pinches or unknown cells
  /// with a convex hull.
  private func contour(_ cells: Set<Grid>, step: Double) -> [SIMD2<Double>]? {
    let corners: [Grid] = [[1,0,0],[1,0,1],[0,0,1],[0,0,0]]
    var edges: [Grid: Grid] = [:]
    for p in cells {
      for i in 0..<4 where !cells.contains(p &+ Self.offsets[i]) {
        if edges.updateValue(p &+ corners[(i + 1) % 4], forKey: p &+ corners[i]) != nil { return nil }
      }
    }
    guard let start = edges.keys.min(by: before) else { return nil }
    let first = edges[start]!
    var p = start, ring: [SIMD2<Double>] = []
    repeat {
      guard let n = edges.removeValue(forKey: p) else { return nil }
      if let after = n == start ? first : edges[n],
        n &- p != after &- n
      { ring.append([Double(n.x) * step, Double(n.z) * step]) }
      p = n
    } while p != start
    return edges.isEmpty ? ring : nil
  }
}

/// Edge-triggered changes only. A continued obstruction or low battery doesn't
/// request another model call on every frame.
public struct MissionEvents: Sendable {
  private var adjacent = Set<String>(), complete = Set<String>(), stalled = Set<String>()
  private var obstacles: [String: MissionEvent.Obstacle] = [:]
  private var short = false
  private var progress: [String: (best: Double, time: Double)] = [:]
  private var last = -Double.infinity
  public init() {}

  public mutating func changes(_ areas: [FoundArea], mission: Mission, now: Double,
    batteryPercent: Double, blocked: [String: MissionEvent.Obstacle] = [:],
    spoken: String? = nil) -> [MissionEvent]
  {
    guard now.isFinite, now >= 0, now > last, (0...100).contains(batteryPercent),
      mission.isConfirmed, Set(areas.map(\.id)).count == areas.count,
      areas.allSatisfy({ $0.area.isValid && (0...1).contains($0.coverage)
        && (0...100).contains($0.batteryPercent) }) else { return [] }
    last = now
    var events: [MissionEvent] = [], cost = 0.0
    for a in areas {
      if !mission.scan.contains(where: { $0.id == a.id }) {
        if !adjacent.contains(a.id), isAdjacent(a.area, to: mission.scan) {
          adjacent.insert(a.id)
          events.append(.adjacent(a.id))
        }
        continue
      }
      if a.coverage >= 1 {
        if complete.insert(a.id).inserted { events.append(.finished(a.id)) }
        continue
      }
      cost += a.batteryPercent
      if let obstacle = blocked[a.id], obstacles[a.id] != obstacle {
        events.append(.blocked(a.id, obstacle))
      }
      if let state = progress[a.id], a.coverage <= state.best {
        if now - state.time >= 60, stalled.insert(a.id).inserted { events.append(.stalled(a.id)) }
      } else {
        progress[a.id] = (a.coverage, now)
        stalled.remove(a.id)
      }
    }
    obstacles = blocked
    if cost > batteryPercent, !short { events.append(.batteryShort) }
    short = cost > batteryPercent
    if let spoken, !spoken.isEmpty { events.append(.spoken(spoken)) }
    return events
  }

  private enum Relation { case covered, adjacent, separate }

  private func isAdjacent(_ a: AreaProposal, to scan: [Area]) -> Bool {
    var touches = false
    for area in scan {
      switch relation(a, area) {
      case .covered: return false
      case .adjacent: touches = true
      case .separate: continue
      }
    }
    return touches
  }

  private func relation(_ a: AreaProposal, _ b: Area) -> Relation {
    if let lo = a.floor, let hi = a.ceiling, let floor = b.floor, let ceiling = b.ceiling,
      lo >= ceiling || hi <= floor { return .separate }
    // Room IDs and plan IDs differ. Look for actual new ground, including a
    // crossing where neither polygon has a vertex near the other boundary.
    typealias Point = SIMD2<Double>
    func side(_ p: Point, _ q: Point, _ r: Point) -> Double {
      (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)
    }
    var outside = false
    for i in a.outline.indices {
      let p = a.outline[i], q = a.outline[(i + 1) % a.outline.count]
      var inside = false, boundary = false
      for j in b.outline.indices {
        let u = b.outline[j], v = b.outline[(j + 1) % b.outline.count]
        let s = side(u, v, p)
        if s * side(u, v, q) < 0 && side(p, q, u) * side(p, q, v) < 0 { return .adjacent }
        if s == 0 && ((p - u) * (p - v)).sum() <= 0 { boundary = true }
        if (u.y > p.y) != (v.y > p.y), (s > 0) == (v.y > u.y) { inside.toggle() }
      }
      if !inside && !boundary { outside = true }
    }
    if !outside { return .covered }
    let margin = 2 * a.error + b.error
    func near(_ p: SIMD2<Double>, _ ring: [SIMD2<Double>]) -> Bool {
      for i in ring.indices {
        let u = ring[i], v = ring[(i + 1) % ring.count] - u
        let n = (v * v).sum()
        if n == 0 { continue }
        let d = p - u - v * min(1, max(0, ((p - u) * v).sum() / n))
        if (d * d).sum() <= margin * margin { return true }
      }
      return false
    }
    let touches = a.outline.contains { near($0, b.outline) } || b.outline.contains { near($0, a.outline) }
    return touches ? .adjacent : .separate
  }
}
