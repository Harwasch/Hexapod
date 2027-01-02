import DroneKit
import Foundation

@testable import DroneSimulated

/// A frozen, scene-only mask and a replay of the original exposure scorers.
/// Keep the original denominator, v1 denominator and excluded weight separate.
struct ReachScore {
  static let version = "reachable-v1"
  struct Metric: Encodable {
    var total = 0.0, embedded = 0.0, unresolved = 0.0, reachable = 0.0
    var legacyWeight = 0.0, legacySeen = 0.0, seen = 0.0
    var legacy, score, unreachable, unresolvedShare: Double?

    mutating func add(_ weight: Double, _ status: LegalViews.Status, embedded: Bool = false) {
      total += weight
      if embedded { self.embedded += weight }
      if status == .unresolved { unresolved += weight }
      if status == .paired { reachable += weight }
    }
    mutating func finish() {
      if legacyWeight > 0 { legacy = legacySeen / legacyWeight }
      if reachable > 0 { score = max(0, min(1, seen / reachable)) }
      if total > 0 {
        unreachable = max(0, (total - reachable - unresolved) / total)
        unresolvedShare = unresolved / total
      }
    }
  }
  struct Scope: Encodable {
    var surface = Metric(), coarse = Metric(), close = Metric()
    mutating func finish() {
      surface.finish()
      coarse.finish()
      close.finish()
    }
  }
  struct Report: Encodable {
    let version: String
    let ceiling: String?
    let launch: P
    let cameras: Int
    var home: Scope?
    var room: Scope
  }
  let world: SimulatedWorld
  let roomOnly: Bool
  let threshold: Double
  let old: Surface
  let floor: Footprint
  var faces: Surface
  var wide = Set<P>(), fine = Set<P>()
  var home = Scope(), room = Scope()

  init(_ world: SimulatedWorld, mission: Mission, beside folder: URL? = nil, shared: URL? = nil,
    roomOnly requested: Bool = false) throws {
    let watch = try MaskDeadline(world)
    defer { watch.finish() }
    let legal = try LegalViews(world, mission: mission)
    self.world = world
    threshold = world.doorway?.z ?? world.space.outline[0].y
    // Also covers Offline/detailBySurface, which builds a drawn room directly.
    let outline = world.space.outline
    let z = threshold
    let clipped = outline.map { SIMD2($0.x, max($0.y, z)) }
    let area = mission.mayFly[0]
    let limit = requested || (area.outline == clipped && (area.source == .drawn || clipped != outline))
    guard !limit || mission.mayFly[0].outline == clipped else {
      throw DroneFailure.refused("Room mask requires the start-room permission")
    }
    roomOnly = limit
    floor = Footprint(world)
    old = Surface(world)
    faces = old
    faces.buckets.removeAll()
    faces.area = 0
    let patches = Surface(world, allPatches: true)
    func order(_ a: SIMD2<Int>, _ b: SIMD2<Int>) -> Bool { (a.x, a.y) < (b.x, b.y) }
    let exposed = patches.buckets.keys.sorted(by: order).flatMap { patches.buckets[$0]! }
      .filter { legal.exposed($0.centre, $0.normal) }
    let cells = floor.buckets.keys.sorted(by: order).flatMap { floor.buckets[$0]! }
    watch.mark("cache lock")
    let mask = try ReachMask.load(
      ReachInputs(world, mission: mission, roomOnly: limit), count: exposed.count + 2 * cells.count,
      beside: folder, shared: shared
    ) {
      var values = [LegalViews.Status]()
      for (i, patch) in exposed.enumerated() {
        if limit && !inside(patch) {
          values.append(.impossible)
          continue
        }
        watch.mark("surface patch \(i)/\(exposed.count) at \(patch.centre), normal \(patch.normal)")
        values.append(legal.status(patch.centre, patch.normal))
      }
      for cell in cells {
        if limit && cell.p.z < z {
          values.append(.impossible)
          values.append(.impossible)
          continue
        }
        watch.mark("close cell at \(cell.p)")
        let close = legal.status(cell.p, cell.n, gsd: 0.0025)
        values.append(close)
        watch.mark("coarse cell at \(cell.p)")
        values.append(close == .paired ? close : legal.status(cell.p, cell.n, gsd: 0.01))
      }
      return values
    }
    for (f, status) in zip(exposed, mask) {
      home.surface.add(f.area, status)
      if inside(f) { room.surface.add(f.area, status) }
      if status == .paired {
        faces.buckets[Reachability.tile(f.centre), default: []].append(f)
        faces.area += f.area
      }
    }
    for (i, cell) in cells.enumerated() {
      let p = cell.p
      let embedded = !legal.exposed(p, cell.n)
      let close = mask[exposed.count + 2 * i]
      let coarse = mask[exposed.count + 2 * i + 1]
      if coarse == .paired { wide.insert(p) }
      if close == .paired { fine.insert(p) }
      home.coarse.add(1, coarse, embedded: embedded)
      home.close.add(1, close, embedded: embedded)
      if p.z >= threshold {
        room.coarse.add(1, coarse, embedded: embedded)
        room.close.add(1, close, embedded: embedded)
      }
    }
  }

  func inside(_ f: Surface.Patch) -> Bool { f.centre.z + 0.00001 * f.normal.z >= threshold }

  func score(_ cameras: [Pose], ceiling: String?, blur: PairBlur? = nil,
    checkLegacy: ((Scope) -> Void)? = nil) -> Report {
    blur?.roomOnly = roomOnly
    var h = home
    var r = room
    var legacy = old
    var surface = faces
    var plan = floor
    for (i, camera) in cameras.enumerated() {
      let e = Exposure(
        time: Double(i) / 4, body: camera, camera: camera, velocity: .zero, world: world)
      legacy.observe(e)
      blur?.frame(i, camera: camera)
      surface.observe(e) { patch, depth in
        blur?.surface(patch, depth: depth, room: inside(patch))
      }
      plan.observe(e) { cell, depth, detailed in
        blur?.horizontal(cell, depth: depth, detailed: detailed, room: cell.p.z >= threshold,
          wide: wide.contains(cell.p), fine: fine.contains(cell.p))
      }
    }
    h.surface.legacyWeight = old.area
    h.surface.legacySeen = legacy.seen
    h.surface.seen = surface.seen
    r.surface.legacyWeight = old.remaining.filter(inside).reduce(0) { $0 + $1.area }
    r.surface.legacySeen = max(
      0, r.surface.legacyWeight - legacy.remaining.filter(inside).reduce(0) { $0 + $1.area })
    r.surface.seen =
      surface.seen == 0
      ? 0
      : max(0, r.surface.reachable - surface.remaining.filter(inside).reduce(0) { $0 + $1.area })
    let left = plan.buckets.values.joined()
    let missing = Set(left.filter { !$0.counted }.map(\.p))
    let distant = Set(left.map(\.p))
    for cell in floor.buckets.values.joined() {
      let p = cell.p
      func count(_ scope: inout Scope) {
        scope.coarse.legacyWeight += 1
        scope.close.legacyWeight += 1
        if !missing.contains(p) {
          scope.coarse.legacySeen += 1
          if wide.contains(p) { scope.coarse.seen += 1 }
        }
        if !distant.contains(p) {
          scope.close.legacySeen += 1
          if fine.contains(p) { scope.close.seen += 1 }
        }
      }
      count(&h)
      if p.z >= threshold { count(&r) }
    }
    h.finish()
    r.finish()
    checkLegacy?(h)
    return Report(
      version: Self.version, ceiling: ceiling, launch: world.launch.position,
      cameras: cameras.count, home: roomOnly ? nil : h, room: r)
  }
}
