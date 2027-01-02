import DroneKit
import Foundation

/// Survey data only. No clock is reset by a command or by another image
/// from the same bearing. One new witness is enough, however long it took.
struct RoomTaskLife {
  private var dry = 0
  private var places = [Key: Int]()
  private var misses = [Int: Int]()
  var exhausted: Bool { dry >= 4 }
  func available(at p: Point) -> Bool { places[Key(p), default: 0] < 2 }
  func available(patch: Int) -> Bool { misses[patch, default: 0] < 2 }
  mutating func record(at p: Point, gain: Int, missed: [Int]) {
    for j in missed { misses[j, default: 0] += 1 }
    if gain == 0 {
      dry += 1
      places[Key(p), default: 0] += 1
    } else {
      dry = 0
    }
  }
}

/// Keep patch IDs stable across the finite close pass. Price only new
/// first bearings and independent second bearings. Exact admission remains
/// in RoomPass on selection, on offer and throughout execution.
struct RoomFinish {
  let targets: [RoomPatch]
  let lens: Lens
  var fine = true
  var occupied = Set<Key>()
  private var first = [Int: RoomView]()
  private(set) var paired = Set<Int>()
  var waiting: Int { first.count - paired.count }
  var witnesses: Int { first.count + paired.count }
  private(set) var life = RoomTaskLife()
  private(set) var options = [RoomView]()
  private var spent = Set<Int>()
  private(set) var refusals = [String: Int]()

  init(targets: [RoomPatch], lens: Lens) {
    self.targets = targets
    self.lens = lens
  }

  func sees(_ view: RoomView, _ j: Int) -> Bool {
    let patch = targets[j]
    guard view.sees(patch, lens: lens) else { return false }
    let d = view.position - patch.centre
    if fine && (d * d).sum() > 0.0025 * 3840 * lens.fx * (d * patch.normal).sum() { return false }
    let steps = Int(ceil(d.length / Key.size))
    for i in 3..<max(3, steps) {
      let p = patch.centre + d * (Double(i) / Double(steps))
      if occupied.contains(Key(p / 2)) { return false }
    }
    return true
  }

  private func earns(_ view: RoomView, _ j: Int) -> Bool {
    guard !paired.contains(j), life.available(patch: j) else { return false }
    return first[j].map { view.independent(of: $0, at: targets[j].centre) } ?? true
  }

  @discardableResult mutating func capture(
    _ actual: RoomView, expected: [Int] = [], seed: Bool = false
  ) -> Int {
    // A first bearing advances the work but earns no completed area.
    let before = paired.count
    var gained = Set<Int>()
    for j in targets.indices where earns(actual, j) && sees(actual, j) {
      if first[j] == nil { first[j] = actual } else { paired.insert(j) }
      gained.insert(j)
    }
    if fine && !seed {
      life.record(
        at: actual.position, gain: gained.count, missed: expected.filter { !gained.contains($0) })
    }
    return paired.count - before
  }

  mutating func failed(_ view: RoomView) {
    if fine { life.record(at: view.position, gain: 0, missed: []) }
  }

  mutating func add(_ view: RoomView) {
    var v = view
    v.hits = targets.indices.filter { earns(v, $0) && sees(v, $0) }
    if !v.hits.isEmpty { options.append(v) }
  }

  /// Call once per close picture. A choice is consumed even if its leg
  /// is interrupted. Cold cells need an admissible partner before spending
  /// time on their first image. No permission carries to that future leg.
  mutating func pick(from here: RoomView, station: (Point) -> Bool, reject: (RoomView) -> String?)
    -> RoomView?
  {
    guard !life.exhausted else { return nil }
    refusals = [:]
    var places = [Point: Bool]()
    var ranked = [(id: Int, score: Double, turn: Double)]()
    var byPatch = [[Int]](repeating: [], count: targets.count)
    for i in options.indices where !spent.contains(i) {
      let v = options[i]
      if places[v.position] == nil {
        places[v.position] = life.available(at: v.position) && station(v.position)
      }
      guard places[v.position] == true else {
        refusals["station", default: 0] += 1
        continue
      }
      var gain = 0.0
      for j in v.hits where earns(v, j) {
        if first[j] != nil {
          gain += 1
        } else {
          gain += 0.25
          byPatch[j].append(i)
        }
      }
      if gain == 0 { continue }
      let turn = abs(wrapped(v.yaw - here.yaw))
      let travel = (v.position - here.position).length / 0.5
      let tilt = abs(v.pitch - here.pitch) / 0.16
      let demand = turn / max(1, travel, tilt)
      let price = 1 + 0.10 * max(travel, tilt) + 0.32 * turn + 0.4 * demand
      ranked.append((i, gain / price, turn))
    }
    ranked.sort { a, b in
      if a.score != b.score { return a.score > b.score }
      return a.turn == b.turn ? a.id < b.id : a.turn < b.turn
    }
    var checked = [Int: Bool]()
    func admitted(_ i: Int) -> Bool {
      if let value = checked[i] { return value }
      if let why = reject(options[i]) {
        refusals[why, default: 0] += 1
        checked[i] = false
        return false
      }
      checked[i] = true
      return true
    }
    for row in ranked where admitted(row.id) {
      var v = options[row.id]
      v.hits = v.hits.filter { earns(v, $0) }
      guard
        v.hits.contains(where: { first[$0] != nil })
          || v.hits.contains(where: { j in
            byPatch[j].contains { k in
              options[k].independent(of: v, at: targets[j].centre) && admitted(k)
            }
          })
      else { continue }
      spent.insert(row.id)
      return v
    }
    return nil
  }
}

extension RoomTour {
  /// Keep an explicit floor prior even when the sketch has no ceiling
  /// returns or lacks enough samples to fit a tangent on a low object.
  func finish(
    _ sketch: RoomSketch, map: Volume, after cameras: [RoomView], station: (Point) -> Bool
  ) -> RoomFinish {
    let samples = sketch.patches(in: map).filter {
      ($0.centre - low).min() > 0.12 && (high - $0.centre).min() > 0.12
    }
    let size = high - low
    let nx = Int(ceil(size.x / 0.30))
    let nz = Int(ceil(size.z / 0.30))
    var patches = [RoomPatch]()
    for i in 0..<nx {
      for k in 0..<nz {
        var p =
          low
          + Point(
            (Double(i) + 0.5) * size.x / Double(nx), 0, (Double(k) + 0.5) * size.z / Double(nz))
        p.y = map.terrain[Key(p).column] ?? low.y
        patches.append(RoomPatch(centre: p, normal: Point(0, 1, 0), area: 0.09))
      }
    }
    var bank = RoomFinish(
      targets: patches + samples.filter { $0.normal.y > 0.6 }, lens: profile.lens)
    bank.occupied = Set(samples.map { Key($0.centre / 2) })
    for c in cameras { bank.capture(c, seed: true) }
    var positions = [Point]()
    func include(_ q: Point) {
      guard mission.allows(q, halfExtents: hull),
        !positions.contains(where: { ($0 - q).length < 0.16 }), station(q)
      else { return }
      positions.append(q)
    }
    include(home)
    for c in cameras { include(c.position) }
    // Also propose intermediate radii and a higher oblique ring. A pure
    // yaw change cannot supply the second angle at an edge of the yard.
    for height in [0.0, 0.55, 1.05, -0.4] {
      for radius in [0.0, 0.6, 1.12, 1.65, 2.2, 2.8] {
        for k in 0..<(radius == 0 ? 1 : 12) {
          let angle = Double(k) * Double.pi / 6
          include(home + Point(cos(angle) * radius, height, sin(angle) * radius))
        }
      }
    }
    for (i, q) in positions.enumerated() {
      for pitch in [-0.52, -0.78, -1.06, -1.45] where profile.gimbalRange.contains(pitch) {
        let count = pitch < -1.3 ? 4 : 12
        for k in 0..<count {
          let yaw = wrapped(2 * Double.pi * Double(k) / Double(count))
          bank.add(RoomView(node: i, position: q, yaw: yaw, pitch: pitch))
        }
      }
    }
    return bank
  }
}

/// A request survives a missed shutter. Two tilts at a station, two
/// nearby baselines and a fallback pose are all distinct requests.
struct RoomAttempt: Hashable {
  let place: Point
  let yaw, pitch: Double
  init(_ v: RoomView) {
    place = v.position
    yaw = wrapped(v.yaw)
    pitch = v.pitch
  }
}

/// Only called on mode 4 surface work. A round includes all the partners
/// selected together. No command or repeat image advances the witness count.
struct RoomSurfaceWork {
  private var failures = [RoomAttempt: Int]()
  private(set) var retired = Set<RoomAttempt>()
  private var previous = 0
  private var dryRounds = 0
  private var refined = false

  /// Score a round against its own sketch. Replaying the earlier cameras
  /// keeps a newly mapped table from counting as progress by itself.
  mutating func sheet(
    _ planner: RoomTour, sketch: RoomSketch, map: Volume, completed: [RoomView]
  ) -> RoomFinish {
    let hints = planner.interior(sketch, map: map)
    var result = RoomFinish(targets: planner.shell() + hints, lens: planner.profile.lens)
    result.fine = false
    result.occupied = Set(hints.map { Key($0.centre / 2) })
    for v in completed { result.capture(v, seed: true) }
    previous = result.witnesses
    return result
  }

  /// Exhaust geometric pairs first. Keep one full mode 3 fine batch for
  /// oblique walls and ceiling before switching to the floor close grid.
  mutating func next(
    _ planner: RoomTour, sketch: RoomSketch, map: Volume, completed: [RoomView],
    station: (Point) -> Bool
  ) -> [RoomView] {
    if let route = planner.plan(
      sketch, map: map, detailAfter: completed, surfaceDetail: true, surfaceOnly: true,
      excluding: retired, station: station), !route.views.isEmpty
    {
      return route.views
    }
    guard !refined else { return [] }
    refined = true
    return planner.plan(
      sketch, map: map, detailAfter: completed, surfaceDetail: true,
      excluding: retired, station: station)?.views ?? []
  }

  mutating func finish(_ requested: RoomView) {
    retired.insert(RoomAttempt(requested))
  }

  /// Apply the same arrival window as the shutter to the original aim.
  /// A fallback counts against its attempt limit. Only the next solve
  /// can ask for it again, after crediting the picture we actually got.
  mutating func captured(_ requested: RoomView, actual: RoomView) {
    if (requested.position - actual.position).length <= 0.09,
      abs(wrapped(requested.yaw - actual.yaw)) < 0.045,
      abs(requested.pitch - actual.pitch) < 0.04
    {
      finish(requested)
    } else {
      _ = retry(requested)
    }
  }

  mutating func retry(_ requested: RoomView) -> Bool {
    let key = RoomAttempt(requested)
    failures[key, default: 0] += 1
    if failures[key, default: 0] >= 3 { finish(requested) }
    return !retired.contains(key)
  }

  mutating func advance(witnesses: Int) -> Bool {
    dryRounds = witnesses > previous ? 0 : dryRounds + 1
    previous = witnesses
    return dryRounds < 2
  }
}
