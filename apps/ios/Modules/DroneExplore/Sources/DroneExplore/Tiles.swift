import Foundation

extension Key {
  var tile: Key { Key(x >> 4, y >> 4, z >> 4) }
  var block: Int { Int(((x & 12) << 2) | (z & 12) | ((y & 12) >> 2)) }
  var bit: UInt64 { 1 << Int(((x & 3) << 4) | ((z & 3) << 2) | (y & 3)) }
}

enum MapVote { case hit, withdraw, clear, reopen }

/// 2.56 m pages. An entirely observed clear 64 cm cube takes one bit.
/// Mixed cubes refine to 16 cm without propagating evidence to neighbours.
private struct Tile: Codable, Sendable {
  struct Block: Codable, Sendable {
    var open: UInt64 = 0
    var uncertain: UInt64 = 0
    var solid: UInt64 = 0
  }
  var clear: UInt64 = 0
  var fine: [Int: Block] = [:]

  func read(_ k: Key) -> Int8 {
    if clear & (1 << k.block) != 0 { return 1 }
    guard let b = fine[k.block] else { return 0 }
    if b.open & k.bit != 0 { return 1 }
    if b.solid & k.bit != 0 { return -1 }
    return b.uncertain & k.bit != 0 ? -2 : 0
  }

  mutating func vote(_ k: Key, _ vote: MapVote) {
    let flag: UInt64 = 1 << k.block
    if clear & flag != 0 {
      if vote == .clear || vote == .reopen { return }
      clear &= ~flag
      fine[k.block] = Block(open: .max)
    }
    let bit = k.bit
    var b = fine[k.block] ?? Block()
    if vote == .hit {
      b.open &= ~bit
      b.solid |= bit
      b.uncertain &= ~bit
    } else if vote == .withdraw {
      b.open &= ~bit
      if b.solid & bit == 0 { b.uncertain |= bit }
    } else if vote == .reopen || (b.solid | b.uncertain) & bit == 0 {
      b.open |= bit
      b.solid &= ~bit
      b.uncertain &= ~bit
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

  mutating func vote(_ key: Key, solid: Bool) {
    vote(key, solid ? .hit : .clear)
  }

  mutating func vote(_ key: Key, _ vote: MapVote) {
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
    hot[id, default: Tile()].vote(key, vote)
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
