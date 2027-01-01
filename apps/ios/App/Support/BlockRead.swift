import Foundation

struct BlockRead: Sendable {
  enum Result: Sendable {
    case longer(Int), index([Block]), bytes(Data), failed, cancelled
  }

  let feed: PlaceFeed
  let visit: UUID
  let version: Int
  let fetch: BlockRange.Fetch

  private func key(_ id: Int) -> BlockStore.Key {
    .init(scene: feed.scene, version: version, id: id)
  }

  func index(_ length: Int, in store: isolated PlaceModelStore) async throws -> Result {
    try Task.checkCancellation()
    let file = key(-1)
    let cached = store.blocks.reserveIndex(file, visit: visit)
    if let size = cached, size > length, size <= (16 << 20) + 12 { return .longer(size) }
    if let data = store.blocks.read(file, visit: visit, limit: length) {
      if let blocks = try? BlockPack.readIndex(data) { return .index(blocks) }
      store.blocks.remove(file)
    }
    // A damaged cache entry's length is only a reservation, never a network range.
    let ask = cached == nil ? length : BlockPack.first
    let range = BlockRange(feed: feed, version: version, start: 0, lengths: [ask])
    let data = try await range.read(fetch)[0]
    try Task.checkCancellation()
    let end = try BlockPack.indexEnd(data)
    if end > ask, ask == BlockPack.first, data.count == ask { return .longer(end) }
    let blocks = try BlockPack.readIndex(data)
    store.blocks.write(data.prefix(end), key: file, visit: visit)
    return .index(blocks)
  }

  /// A partial disk hit can split one run of siblings into two shorter reads.
  func bodies(_ blocks: [Block], in store: isolated PlaceModelStore) async throws -> [Result] {
    try Task.checkCancellation()
    var results = blocks.map { block -> Result in
      let file = key(block.id)
      if let data = store.blocks.read(file, visit: visit, limit: block.length), data.count == block.length {
        return .bytes(data)
      }
      return .failed
    }
    var i = 0
    while i < blocks.count {
      guard case .failed = results[i] else { i += 1; continue }
      let start = i
      while i < blocks.count, case .failed = results[i] { i += 1 }
      let range = BlockRange(feed: feed, version: version, start: blocks[start].start,
        lengths: blocks[start..<i].map(\.length))
      do {
        let parts = try await range.read(fetch)
        try Task.checkCancellation()
        for j in start..<i {
          let data = parts[j - start]
          store.blocks.write(data, key: key(blocks[j].id), visit: visit)
          results[j] = .bytes(data)
        }
      } catch {
        try Task.checkCancellation()
        if error is CancellationError || (error as? URLError)?.code == .cancelled {
          for j in start..<i { results[j] = .cancelled }
        }
      }
    }
    return results
  }
}

extension PlaceModelStore {
  func openBlocks(_ scene: UUID, versions: Set<Int>, visit: UUID) {
    if !Task.isCancelled { blocks.open(scene, versions: versions, visit: visit) }
  }

  func closeBlocks(_ scene: UUID, visit: UUID) {
    blocks.close(scene, visit: visit)
  }

  func badBlock(_ key: BlockStore.Key) {
    blocks.remove(key)
  }
}
