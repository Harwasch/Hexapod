import Foundation

extension Key {
  var tile: Key { Key(x >> 4, y >> 4, z >> 4) }
  var block: Int { Int(((x & 12) << 2) | (z & 12) | ((y & 12) >> 2)) }
  var bit: UInt64 { 1 << Int(((x & 3) << 4) | ((z & 3) << 2) | (y & 3)) }
}

/// Keep the classification with the page, including when it goes cold.
/// Only a band over previously clear air can be cleared by one better ray.
struct RayOrigin: Sendable, Codable {
  let position: Point
  let bound: Double
}

private struct Recheck: Sendable, Codable {
  var fringe: Double?
  var front: BandFront?
  var witnesses = [RayOrigin]()
}

/// 2.56 m pages. An entirely observed clear 64 cm cube takes one bit.
/// Mixed cubes refine to 16 cm without propagating evidence to neighbours.
private struct Tile: Codable, Sendable {
  struct Block: Codable, Sendable {
    var open: UInt64 = 0
    var once: UInt64 = 0
    var twice: UInt64 = 0
    var solid: UInt64 = 0
  }
  var clear: UInt64 = 0
  var fine: [Int: Block] = [:]
  private var rechecks: [Int: Recheck] = [:]

  func read(_ k: Key) -> Int8 {
    if clear & (1 << k.block) != 0 { return 1 }
    guard let b = fine[k.block] else { return 0 }
    return b.open & k.bit != 0 ? 1 : b.solid & k.bit != 0 ? -1 : 0
  }

  func front(_ k: Key) -> BandFront? {
    rechecks[k.block * 64 + k.bit.trailingZeroBitCount]?.front
  }

  mutating func vote(
    _ k: Key, solid: Bool, band: Double?, front: BandFront?, origin: RayOrigin?, through: Double?
  ) {
    let flag: UInt64 = 1 << k.block
    if clear & flag != 0 {
      if !solid { return }
      clear &= ~flag
      fine[k.block] = Block(open: .max)
    }
    let bit = k.bit
    var b = fine[k.block] ?? Block()
    let index = k.block * 64 + bit.trailingZeroBitCount
    if solid {
      // Any endpoint or mesh hit dominates, in either arrival order.
      if let band, b.open & bit != 0 || rechecks[index]?.fringe != nil {
        let old = rechecks[index]
        var retained = front
        if b.open & bit == 0 {
          retained = front.flatMap { old?.front?.including($0) }
        }
        rechecks[index] = Recheck(fringe: min(band, old?.fringe ?? .infinity), front: retained)
      } else {
        rechecks[index] = nil
      }
      b.open &= ~bit
      b.solid |= bit
      b.once &= ~bit
      b.twice &= ~bit
    } else if b.solid & bit != 0, let origin {
      var check = rechecks[index] ?? Recheck()
      let clearer = (through ?? .infinity) < (check.fringe ?? 0)
      if !clearer {
        // A second pixel or hovering frame cannot supply another baseline.
        guard check.witnesses.allSatisfy({
          ($0.position - origin.position).length >= 0.18 + $0.bound + origin.bound
        }) else { return }
        if check.witnesses.count < 2 {
          check.witnesses.append(origin)
          rechecks[index] = check
          return
        }
      }
      rechecks[index] = nil
      b.open |= bit
      b.solid &= ~bit
    } else if b.solid & bit == 0 || b.twice & bit != 0 {
      if b.solid & bit != 0 { rechecks[index] = nil }
      b.open |= bit
      b.solid &= ~bit
    } else if b.once & bit == 0 {
      b.once |= bit
    } else {
      b.twice |= bit
    }
    if b.open == .max {
      clear |= flag
      fine[k.block] = nil
    } else {
      fine[k.block] = b
    }
  }
}

/// Immutable files preserve old guard snapshots. A short read, corruption,
/// or a failed write poisons the entire page, including subsequent votes.
private final class Page: Sendable {
  let url: URL
  let bytes: Int
  let digest: Int
  init(_ tile: Tile) throws {
    let data = try PropertyListEncoder().encode(tile)
    bytes = data.count
    digest = data.hashValue
    url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try data.write(to: url, options: .atomic)
  }
  deinit { try? FileManager.default.removeItem(at: url) }
  func read() -> Tile? {
    guard let file = try? FileHandle(forReadingFrom: url) else { return nil }
    defer { try? file.close() }
    guard let data = try? file.read(upToCount: bytes + 1), data.count == bytes,
      data.hashValue == digest
    else { return nil }
    return try? PropertyListDecoder().decode(Tile.self, from: data)
  }
}

struct Tiles: Sendable {
  private var hot = [Key: Tile]()
  private var cold = [Key: Page]()
  private var failed = Set<Key>()
  var capacity = 512
  var isEmpty: Bool { hot.isEmpty && cold.isEmpty }
  var files: [URL] { cold.values.map(\.url) }

  subscript(_ k: Key) -> Int8 {
    if let tile = hot[k.tile] { return tile.read(k) }
    if let page = cold[k.tile] { return page.read()?.read(k) ?? -1 }
    return failed.contains(k.tile) ? -1 : 0
  }

  // A launch may straddle the page below its support plane. Missing
  // (never observed) space under a measured pad is distinct from I/O loss.
  func intact(_ id: Key) -> Bool {
    if failed.contains(id) { return false }
    if let page = cold[id] { return page.read() != nil }
    return true
  }

  func intact(from a: Point, to b: Point) -> Bool {
    guard !cold.isEmpty || !failed.isEmpty else { return true }
    let lo = Key(a).tile
    let hi = Key(b).tile
    for x in lo.x...hi.x {
      for y in lo.y...hi.y {
        for z in lo.z...hi.z where !intact(Key(x, y, z)) { return false }
      }
    }
    return true
  }

  mutating func close(_ id: Key) {
    hot[id] = nil
    cold[id] = nil
    failed.insert(id)
  }

  func front(_ key: Key) -> BandFront? {
    // Cold or failed pages lose the optional refinement, never the veto.
    hot[key.tile]?.front(key)
  }

  mutating func vote(
    _ key: Key, solid: Bool, band: Double? = nil, front: BandFront? = nil,
    origin: RayOrigin? = nil, through: Double? = nil
  ) {
    let id = key.tile
    if hot[id] == nil {
      if failed.contains(id) { return }
      if let disk = cold.removeValue(forKey: id) {
        guard let tile = disk.read() else {
          close(id)
          return
        }
        hot[id] = tile
      }
    }
    hot[id, default: Tile()].vote(
      key, solid: solid, band: band, front: front, origin: origin, through: through)
  }

  mutating func focus(near position: Point) {
    let centre = Key(position).tile
    func distance(_ k: Key) -> Int32 {
      max(abs(k.x - centre.x), abs(k.y - centre.y), abs(k.z - centre.z))
    }
    if !cold.isEmpty {
      for (id, page) in cold where distance(id) <= 2 {
        guard let tile = page.read() else {
          close(id)
          continue
        }
        hot[id] = tile
        cold[id] = nil
      }
    }
    guard hot.count > capacity else { return }
    let order = hot.keys.sorted { distance($0) > distance($1) }
    for id in order.prefix(hot.count - capacity) {
      guard let tile = hot.removeValue(forKey: id) else { continue }
      do { cold[id] = try Page(tile) } catch { close(id) }
    }
  }
}
