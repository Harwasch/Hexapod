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
    let (spaces, roofs) = self.spaces(grid, Set(grid.keys).subtracting(portals.keys), beyond, step)
    let box = Mission.swept(halfExtents, clearance)
    var parts: [[Grid]] = []
    for space in spaces {
      // What a yes would open is wider than the cells by the drone itself, and that closes the gap
      // around a chair or a post.
      if beyond.contains(space[0]), contour(ground(space, box, step), step: step / 2) != nil {
        parts.append(space)
      } else {
        parts.append(contentsOf: pieces(space, step))
      }
    }
    var next: [Grid: String] = [:], used = Set<String>(), result: [FoundArea] = []
    // Too small to ask about, or not seen well enough yet: it can only be a way to something.
    var ways = Set(portals.keys)
    for part in parts where beyond.contains(part[0]) && Double(part.count) * step * step < Self.smallest {
      ways.formUnion(part)
    }
    let taken = Set(mission.map { ($0.scan + $0.mayFly).map(\.id) } ?? [])
    parts.sort { $0.count == $1.count ? before($0[0], $1[0]) : $0.count > $1.count }
    for part in parts {
      let start = part[0], roof = roofs[start]!, outside = beyond.contains(start)
      var matches = [String: Int]()
      var kinds = Set<MissionCell.Passage>()
      var exterior = false
      var cost = 0.0, coverage = 0.0
      var travel = Double.infinity
      for p in part {
        let cell = grid[p]!
        cost += cell.batteryPercent
        travel = min(travel, cell.travelPercent)
        coverage += cell.coverage
        // What turns up behind an area someone added is new ground, not more of what they saw.
        if let id = previous[p], !used.contains(id), !outside || !taken.contains(id) { matches[id, default: 0] += 1 }
        for d in offsets {
          let n = p &+ d
          if let portal = portals[n] { kinds.insert(portal) }
          if roofs[n] == false { exterior = true }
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
      if !part.contains(where: { $0.y == 0 }) { kind = .level }
      else if roof && exterior { kind = .building }
      else if kinds.contains(.gate) { kind = .gate }
      else if kinds.contains(.doorway) { kind = .doorway }
      else if kinds.contains(.gap) { kind = .gap }
      else { kind = roof ? .room : .ground }
      // A crumb is no place to a person, and to the drone it is one stop at most.
      guard Double(part.count) * step * step >= Self.smallest else { continue }
      let (lower, upper) = Self.span(part.map { grid[$0]! })
      guard let outline = contour(Self.flat(part), step: step)
        ?? (outside ? contour(ground(part, box, step), step: step / 2) : nil) else { continue }
      var area = AreaProposal(id: id, name: kind.rawValue.capitalized, source: .found,
        outline: outline, error: step / 2, floor: lower, ceiling: upper)
      var way: AreaProposal?
      if outside, let mission { way = flyable(part, grid, beyond, ways, mission, box, step, like: area) }
      area = way ?? area
      guard area.isValid else { continue }
      let found = FoundArea(area: area, kind: kind, coverage: coverage / Double(part.count),
        batteryPercent: min(100, cost + travel), travelPercent: min(100, travel))
      if !outside || way != nil { result.append(found) } else { closed.append(found) }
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
    guard let outline = contour(ground(Array(core), box, step), step: step / 2), outline.count <= 512 else { return nil }
    let height = box.y + area.error
    let result = AreaProposal(id: area.id, name: area.name, source: .found, outline: outline,
      error: area.error, floor: lower - height, ceiling: min(upper + height, mission.heightLimit))
    return result.isValid ? result : nil
  }

  /// The cells of half the step that hold all of the drone with its middle anywhere in `cells`.
  private func ground(_ cells: [Grid], _ box: SIMD3<Double>, _ step: Double) -> Set<Grid> {
    // The planner's stops are 0.32 m apart, so half of that on either side. Without it a doorway one
    // cell wide could fall between two stops, and a yes would open a room nobody can reach.
    let half = step / 2
    let wide = (hypot(box.x, box.z) + half + 0.16) / half - 1
    guard wide.isFinite, wide < 256 else { return [] }
    let reach = max(1, Int(wide.rounded(.up)))
    var ground = Set<Grid>()
    for p in cells {
      for x in -reach...(reach + 1) {
        for z in -reach...(reach + 1) { ground.insert([2 * p.x + x, 0, 2 * p.z + z]) }
      }
    }
    return ground
  }

  private func before(_ a: Grid, _ b: Grid) -> Bool { (a.y,a.z,a.x) < (b.y,b.z,b.x) }

  /// Floor in m² where the middle of the drone fits. Less is a corner between furniture: a place of
  /// one stop, about 3% of a battery, that a person would not know by any name.
  private static let smallest = 1.0
  /// Open sky or a roof over less than this is a hole in what was seen, not a yard or a shed.
  private static let yard = 4.0

  private static func flat(_ cells: [Grid]) -> Set<Grid> { Set(cells.map { [$0.x, 0, $0.z] }) }

  private func flood(_ cells: Set<Grid>, _ joins: (Grid, Grid) -> Bool = { _, _ in true }) -> [[Grid]] {
    var rest = cells, groups: [[Grid]] = []
    for start in cells.sorted(by: before) where rest.remove(start) != nil {
      var queue = [start], index = 0
      while index < queue.count {
        let p = queue[index]
        index += 1
        for d in Self.offsets where joins(p, p &+ d) && rest.remove(p &+ d) != nil {
          queue.append(p &+ d)
        }
      }
      groups.append(queue)
    }
    return groups
  }

  /// Touching free ground is one space to a person, whatever stands on it: over a table and under a
  /// lamp the drone has other heights, and the ceiling is seen in patches. No column comes twice, so
  /// a room above another stays apart.
  private func spaces(_ grid: [Grid: MissionCell], _ cells: Set<Grid>, _ beyond: Set<Grid>,
    _ step: Double) -> ([[Grid]], roofs: [Grid: Bool])
  {
    var groups = flood(cells) { beyond.contains($0) == beyond.contains($1) }
    // Over a shelf the free air can start so high that it counts as the next level.
    if Set(cells.map(\.y)).count > 1 {
      groups.sort { $0.count == $1.count ? before($0[0], $1[0]) : $0.count < $1.count }
      var owner: [Grid: Int] = [:]
      for (i, group) in groups.enumerated() { for p in group { owner[p] = i } }
      let levels = Set(cells.map(\.y)).sorted()
      for i in groups.indices {
        let mine = Self.flat(groups[i])
        var into: Int?
        var above = Set<Int>()
        search: for p in groups[i] {
          let here = grid[p]!
          for d in Self.offsets {
            for y in levels where y != p.y {
              let n = Grid(p.x + d.x, y, p.z + d.z)
              guard let j = owner[n], j != i, !above.contains(j), let there = grid[n], there.lower < here.upper,
                here.lower < there.upper, beyond.contains(n) == beyond.contains(p)
              else { continue }
              guard mine.isDisjoint(with: Self.flat(groups[j])) else {
                above.insert(j)
                continue
              }
              into = j
              break search
            }
          }
        }
        guard let into else { continue }
        for p in groups[i] { owner[p] = into }
        groups[into] += groups[i]
        groups[i] = []
      }
    }
    var roofs: [Grid: Bool] = [:], result: [[Grid]] = []
    for group in groups where !group.isEmpty {
      let cell = Dictionary(uniqueKeysWithValues: group.map { (Grid($0.x, 0, $0.z), $0) })
      func covered(_ p: Grid) -> Bool { grid[cell[p]!]!.roof }
      let columns = Set(cell.keys)
      let patches = flood(columns) { columns.contains($1) && covered($0) == covered($1) }
      let large = patches.filter { Double($0.count) * step * step >= Self.yard }
      var known: [Grid: Bool] = [:]
      if large.isEmpty {
        let roof = 2 * columns.filter(covered).count >= columns.count
        for p in columns { known[p] = roof }
      } else {
        // The rest goes with the nearest patch large enough to trust.
        var queue = large.flatMap { $0 }, index = 0
        for p in queue { known[p] = covered(p) }
        while index < queue.count {
          let p = queue[index]
          index += 1
          for d in Self.offsets where columns.contains(p &+ d) && known[p &+ d] == nil {
            known[p &+ d] = known[p]
            queue.append(p &+ d)
          }
        }
      }
      for part in flood(columns, { known[$0] == known[$1] }) {
        for p in part { roofs[cell[p]!] = known[p] ?? false }
        result.append(part.map { cell[$0]! })
      }
    }
    return (result, roofs)
  }

  private func draws(_ cells: Set<Grid>, _ step: Double) -> Bool {
    contour(cells, step: step).map { $0.count <= 512 } ?? false
  }

  /// One outline can't go around a hole, and none may cover ground outside its cells. So a space
  /// around a pillar is cut at the pillar, and cut again only where one outline still won't do.
  private func pieces(_ space: [Grid], _ step: Double) -> [[Grid]] {
    let cell = Dictionary(uniqueKeysWithValues: space.map { (Grid($0.x, 0, $0.z), $0) })
    var open = [Set(cell.keys)], done: [Set<Grid>] = []
    func small(_ part: some Collection<Grid>) -> Bool { Double(part.count) * step * step < Self.smallest }
    while let part = open.popLast() {
      if draws(part, step) {
        done.append(part)
        continue
      }
      var best: (score: SIMD3<Int>, parts: [Set<Grid>])?
      for (axis, line) in cuts(part) {
        let low = part.filter { $0[axis] < line }
        guard !low.isEmpty, low.count < part.count else { continue }
        let sides = (flood(low) + flood(part.subtracting(low))).map { Set($0) }
        let score = SIMD3(sides.filter { !draws($0, step) }.count, sides.filter { !small($0) }.count,
          sides.count)
        if best.map({ (score.x, score.y, score.z) < ($0.score.x, $0.score.y, $0.score.z) }) ?? true {
          best = (score, sides)
        }
      }
      // Unreachable: a part that won't draw is more than one cell, so its middle cuts it.
      guard let best else { continue }
      open += best.parts
    }
    // A cut can leave slivers. Give each to a neighbour when one outline still holds both.
    done.sort { $0.count == $1.count ? before($0.min(by: before)!, $1.min(by: before)!) : $0.count < $1.count }
    var i = 0
    while i < done.count {
      let part = done[i]
      let edge = Set(part.flatMap { p in Self.offsets.map { p &+ $0 } })
      if small(part), let j = done.indices.last(where: {
        $0 != i && !done[$0].isDisjoint(with: edge) && draws(done[$0].union(part), step)
      }) {
        done[j].formUnion(part)
        done.remove(at: i)
        i = 0
      } else {
        i += 1
      }
    }
    return done.map { $0.sorted(by: before).map { cell[$0]! } }
  }

  /// Lines through the holes and the pinched corners nearest the middle, then through the middle.
  private func cuts(_ part: Set<Grid>) -> [(axis: Int, line: Int)] {
    let low = part.reduce(part.first!) { Grid(min($0.x, $1.x), 0, min($0.z, $1.z)) }
    let high = part.reduce(part.first!) { Grid(max($0.x, $1.x), 0, max($0.z, $1.z)) }
    var gaps = Set<Grid>()
    for x in (low.x - 1)...(high.x + 1) {
      for z in (low.z - 1)...(high.z + 1) where !part.contains([x, 0, z]) { gaps.insert([x, 0, z]) }
    }
    var marks = flood(gaps).filter { !$0.contains(Grid(low.x - 1, 0, low.z - 1)) }.map { hole in
      Grid((hole.map(\.x).min()! + hole.map(\.x).max()! + 1) / 2, 0,
        (hole.map(\.z).min()! + hole.map(\.z).max()! + 1) / 2)
    }
    for p in part {
      for z in [-1, 1] where part.contains(p &+ Grid(1, 0, z)) && !part.contains(p &+ Grid(1, 0, 0))
        && !part.contains(p &+ Grid(0, 0, z))
      { marks.append(Grid(p.x + 1, 0, z > 0 ? p.z + 1 : p.z)) }
    }
    let middle = Grid((low.x + high.x + 1) / 2, 0, (low.z + high.z + 1) / 2)
    func away(_ p: Grid) -> Int { abs(p.x - middle.x) + abs(p.z - middle.z) }
    marks.sort { away($0) == away($1) ? before($0, $1) : away($0) < away($1) }
    // A large site has many holes, and each line costs a walk over all of it.
    return (marks.prefix(part.count > 2000 ? 1 : 6) + [middle]).flatMap { [(axis: 0, line: $0.x), (axis: 2, line: $0.z)] }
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
