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
  /// What scanning this one cell takes. The cells of an area add up.
  public let lower, upper, coverage, batteryPercent: Double
  /// Flying here and back, which an area pays only once.
  public let travelPercent: Double
  public let roof: Bool
  public let passage: Passage?
  /// Heights the drone could stop at here with everything the guard keeps around it. Nil where it
  /// would fit but may not go.
  public let station: ClosedRange<Double>?
  public init(x: Int, z: Int, level: Int = 0, lower: Double, upper: Double,
    roof: Bool, coverage: Double, batteryPercent: Double, passage: Passage? = nil,
    travelPercent: Double = 0)
  {
    self.init(x: x, z: z, level: level, lower: lower, upper: upper, roof: roof, coverage: coverage,
      batteryPercent: batteryPercent, passage: passage, travelPercent: travelPercent,
      station: lower < upper ? lower...upper : nil)
  }
  public init(x: Int, z: Int, level: Int = 0, lower: Double, upper: Double,
    roof: Bool, coverage: Double, batteryPercent: Double, passage: Passage? = nil,
    travelPercent: Double = 0, station: ClosedRange<Double>?)
  {
    self.station = station
    self.travelPercent = travelPercent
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
  /// From the last look: ground beyond the outlines that the drone sees but can't get to.
  public private(set) var closed: [FoundArea] = []
  public init() {}

  /// With a mission, ground beyond its outlines becomes areas of its own. Their outline is one the
  /// drone can fly in, from ground it is already allowed on through the passage that leads there.
  /// What has no such way is left out and kept in `closed`.
  public mutating func discover(_ map: some MissionMap, mission: Mission? = nil,
    halfExtents: SIMD3<Double> = .zero, clearance: Double = 0.2) -> [FoundArea]
  {
    closed = []
    let step = map.step
    guard step.isFinite, step > 0, scale == nil || step == scale else { return [] }
    var grid = [Grid: MissionCell]()
    for cell in map.cells {
      let p = Grid(cell.x, cell.level, cell.z)
      guard (-1_000_000...1_000_000).contains(p.x), (-1_000_000...1_000_000).contains(p.z),
        cell.lower.isFinite, cell.upper.isFinite, cell.lower < cell.upper,
        (0...1).contains(cell.coverage), (0...100).contains(cell.batteryPercent),
        cell.travelPercent.isFinite, cell.travelPercent >= 0,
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

    let allowed = mission?.mayFly.map(\.proposal) ?? []
    let beyond = mission == nil ? [] : Set(grid.keys.filter { p in
      !allowed.contains { area in
        // The whole cell, so that no area reaches past an outline by half of one.
        [[-1.0, -1], [1, -1], [1, 1], [-1, 1]].allSatisfy {
          area.contains(centre(p, step) + $0 * (step / 2 - 1e-6))
        } && grid[p]!.lower < area.ceiling ?? .infinity
          && grid[p]!.upper > area.floor ?? -.infinity
      }
    })
    var remaining = Set(grid.keys).subtracting(portals.keys)
    var parts: [[Grid]] = []
    for start in remaining.sorted(by: before) where remaining.remove(start) != nil {
      var queue = [start], index = 0
      while index < queue.count {
        let p = queue[index], cell = grid[p]!
        index += 1
        for d in offsets {
          let n = p &+ d
          if let next = grid[n], next.roof == cell.roof, beyond.contains(n) == beyond.contains(p),
            next.lower < cell.upper, cell.lower < next.upper, remaining.remove(n) != nil
          { queue.append(n) }
        }
      }
      let lower = queue.map { grid[$0]!.lower }.max()!
      let upper = queue.map { grid[$0]!.upper }.min()!
      if lower < upper || beyond.contains(start), let ring = contour(Set(queue), step: step), ring.count <= 512 {
        parts.append(queue)
      } else {
        parts.append(contentsOf: rectangles(queue, grid))
      }
    }
    var next: [Grid: String] = [:], used = Set<String>(), result: [FoundArea] = []
    // Too small to ask about, or not seen well enough yet: it can only be a way to something.
    var ways = Set(portals.keys)
    for part in parts where beyond.contains(part[0]) && Double(part.count) * step * step < 1 {
      ways.formUnion(part)
    }
    let taken = Set(mission.map { ($0.scan + $0.mayFly).map(\.id) } ?? [])
    parts.sort { $0.count == $1.count ? before($0[0], $1[0]) : $0.count > $1.count }
    for part in parts {
      let start = part[0], roof = grid[start]!.roof, outside = beyond.contains(start)
      var matches = [String: Int]()
      var kinds = Set<MissionCell.Passage>()
      var exterior = false
      var lower = -Double.infinity, upper = Double.infinity, cost = 0.0, coverage = 0.0
      var travel = Double.infinity
      for p in part {
        let cell = grid[p]!
        lower = max(lower, cell.lower)
        upper = min(upper, cell.upper)
        cost += cell.batteryPercent
        travel = min(travel, cell.travelPercent)
        coverage += cell.coverage
        // What turns up behind an area someone added is new ground, not more of what they saw.
        if let id = previous[p], !used.contains(id), !outside || !taken.contains(id) { matches[id, default: 0] += 1 }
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
      if outside { (lower, upper) = Self.span(part.map { grid[$0]! }) }
      guard lower < upper, let outline = contour(Set(part), step: step) else { continue }
      var area = AreaProposal(id: id, name: kind.rawValue.capitalized, source: .found,
        outline: outline, error: step / 2, floor: lower, ceiling: upper)
      // A first glimpse through a doorway isn't worth a question yet.
      let large = Double(part.count) * step * step >= 1
      var way: AreaProposal?
      if outside, large, let mission {
        way = flyable(part, grid, beyond, ways, mission, Mission.swept(halfExtents, clearance), step, like: area)
      }
      area = way ?? area
      guard area.isValid else { continue }
      let found = FoundArea(area: area, kind: kind, coverage: coverage / Double(part.count),
        batteryPercent: min(100, cost + travel), travelPercent: min(100, travel))
      if !outside || way != nil { result.append(found) } else if large { closed.append(found) }
    }
    previous = next
    return result
  }

  /// All the heights the drone fits at. Through a doorway it sees no height in every cell of the room
  /// behind, and one height for all of them would hide the room. Like the room it starts in, the
  /// outline only bounds it: each move still needs air the guard has seen free.
  private static func span(_ cells: [MissionCell]) -> (Double, Double) {
    (cells.map(\.lower).min()!, cells.map(\.upper).max()!)
  }

  private func centre(_ p: Grid, _ step: Double) -> SIMD2<Double> {
    [(Double(p.x) + 0.5) * step, (Double(p.z) + 0.5) * step]
  }

  /// Cells say where the middle of the drone fits. A permission has to hold all of it, so the outline
  /// is wider by exactly that. It starts at the nearest cell the drone may already be in, and never
  /// takes in other unconfirmed ground on the way except a passage or a scrap of floor.
  private func flyable(_ part: [Grid], _ grid: [Grid: MissionCell], _ beyond: Set<Grid>,
    _ ways: Set<Grid>, _ mission: Mission, _ box: SIMD3<Double>,
    _ step: Double, like area: AreaProposal) -> AreaProposal?
  {
    var queue = part.filter { grid[$0]!.station != nil }.sorted(by: before), from: [Grid: Grid] = [:], index = 0
    var seen = Set(queue)
    var way: [Grid]?
    while way == nil, index < queue.count {
      let p = queue[index], here = grid[p]!.station!
      index += 1
      if !beyond.contains(p), mission.allows([(Double(p.x) + 0.5) * step,
        (here.lowerBound + here.upperBound) / 2, (Double(p.z) + 0.5) * step], halfExtents: box)
      {
        var path = [p]
        while let last = from[path.last!] { path.append(last) }
        way = path
      }
      for d in Self.offsets {
        let n = p &+ d
        guard let next = grid[n]?.station, next.overlaps(here),
          !beyond.contains(n) || ways.contains(n), seen.insert(n).inserted else { continue }
        from[n] = p
        queue.append(n)
      }
    }
    guard let way else { return nil }
    let core = Set(part).union(way)
    let (lower, upper) = Self.span(core.map { grid[$0]! })
    // The planner's stops are 0.32 m apart, so half of that on either side. Without it a doorway one
    // cell wide could fall between two stops, and a yes would open a room nobody can reach.
    let half = step / 2
    let reach = max(1, Int(((hypot(box.x, box.z) + area.error + 0.16) / half - 1).rounded(.up)))
    var ground = Set<Grid>()
    for p in core {
      for x in -reach...(reach + 1) {
        for z in -reach...(reach + 1) { ground.insert([2 * p.x + x, p.y, 2 * p.z + z]) }
      }
    }
    guard let outline = contour(ground, step: half), outline.count <= 512 else { return nil }
    let height = box.y + area.error
    let result = AreaProposal(id: area.id, name: area.name, source: .found, outline: outline,
      error: area.error, floor: lower - height, ceiling: min(upper + height, mission.heightLimit))
    return result.isValid ? result : nil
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
    var events: [MissionEvent] = [], left: [FoundArea] = []
    for a in areas {
      if !mission.scan.contains(where: { $0.id == a.id }) {
        if !adjacent.contains(a.id), isAdjacent(a.area, to: mission) {
          adjacent.insert(a.id)
          events.append(.adjacent(a.id))
        }
        continue
      }
      if a.coverage >= 1 {
        if complete.insert(a.id).inserted { events.append(.finished(a.id)) }
        continue
      }
      left.append(a)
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
    let cost = left.flightPercent
    if cost > batteryPercent, !short { events.append(.batteryShort) }
    short = cost > batteryPercent
    if let spoken, !spoken.isEmpty { events.append(.spoken(spoken)) }
    return events
  }

  private func isAdjacent(_ a: AreaProposal, to mission: Mission) -> Bool {
    // Reaching past where the drone may fly is new ground, wherever the scan itself is.
    var touches = mission.mayFly.contains { relation(a, $0.proposal) == .adjacent }
    for area in mission.scan {
      switch relation(a, area.proposal) {
      case .covered: return false
      case .adjacent: touches = true
      case .separate: continue
      }
    }
    return touches
  }
}

private enum Relation { case covered, adjacent, separate }

private func relation(_ a: AreaProposal, _ b: AreaProposal) -> Relation {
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

extension Collection where Element == FoundArea {
  /// What one flight over all of these takes. The drone flies on from an area into the one next to
  /// it, so areas that touch share one way there and back, the longest. Areas apart each pay theirs.
  public var flightPercent: Double {
    let areas = Array(self)
    var rest = Set(areas.indices)
    var total = 0.0
    for start in areas.indices where rest.remove(start) != nil {
      var travel = 0.0
      var queue = [start]
      while let i = queue.popLast() {
        travel = Swift.max(travel, areas[i].travelPercent)
        total += areas[i].batteryPercent - areas[i].travelPercent
        for j in areas.indices where rest.contains(j)
          && relation(areas[i].area, areas[j].area) != .separate
        {
          rest.remove(j)
          queue.append(j)
        }
      }
      total += travel
    }
    return total
  }
}
