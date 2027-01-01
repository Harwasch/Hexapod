import Foundation

struct Block: Sendable {
  struct Box: Sendable {
    let low, high: SIMD3<Double>
  }

  struct Picture: Sendable {
    enum Kind: String, Decodable, Sendable { case ktx2, jpeg }
    let width, height: Int
    let kind: Kind

    func bytes(compressed: Bool) -> Double {
      Double(width) * Double(height) * (kind == .ktx2 && compressed ? 1 : 4) * (4.0 / 3)
    }
  }

  let id, parent: Int
  let children: [Int]
  let error: Double
  let box: Box
  let geometry: Double
  let pictures: [Picture]
  var start: Int
  let length: Int
}

/// TVBK, version, index length, the blocks/1 tileset, then the GLBs side by side.
enum BlockPack {
  static let first = 64 << 10
  private static let head = 12
  private enum Invalid: Error { case header, index, box, range, picture }

  static func indexEnd(_ data: Data) throws -> Int {
    guard data.count >= head else { throw Invalid.header }
    func word(_ offset: Int) -> Int {
      (0..<4).reduce(0) { $0 | Int(data[data.startIndex + offset + $1]) << (8 * $1) }
    }
    let length = word(8)
    guard word(0) == 0x4B42_5654, word(4) == 1, length <= 16 << 20 else { throw Invalid.header }
    return head + length
  }

  static func readIndex(_ data: Data) throws -> [Block] {
    let end = try indexEnd(data)
    guard data.count >= end else { throw Invalid.index }
    let json = data.prefix(end).dropFirst(head)
    var blocks = try JSONDecoder().decode(Index.self, from: json).blocks
    for i in blocks.indices {
      let block = blocks[i]
      guard block.start <= Int.max - end - block.length else { throw Invalid.range }
      blocks[i].start += end
    }
    return blocks
  }

  private enum Key: String, CodingKey {
    case asset, extras, schema, root, boundingVolume, box, geometricError, content, at, gpuBytes, textures, children
  }
  private typealias Object = KeyedDecodingContainer<Key>

  private struct Index: Decodable {
    var blocks = [Block]()

    init(from decoder: any Decoder) throws {
      let file = try decoder.container(keyedBy: Key.self)
      let asset = try file.nestedContainer(keyedBy: Key.self, forKey: .asset)
      let info = try asset.nestedContainer(keyedBy: Key.self, forKey: .extras)
      guard try info.decode(String.self, forKey: .schema) == "blocks/1" else { throw Invalid.index }

      // Keep the tree walk off the call stack, including decoding the children.
      let root = try file.nestedContainer(keyedBy: Key.self, forKey: .root)
      var queue = [(root, -1, 0)]
      while blocks.count < queue.count {
        let id = blocks.count
        let (tile, parent, depth) = queue[id]
        let firstChild = queue.count
        if tile.contains(.children) {
          var children = try tile.nestedUnkeyedContainer(forKey: .children)
          // detail_blocks.py stops at depth 16 and splits a block into at most four.
          guard children.isAtEnd || depth < 16, let count = children.count, count <= 4,
            queue.count + count <= 65_536 else { throw Invalid.index }
          while !children.isAtEnd {
            queue.append((try children.nestedContainer(keyedBy: Key.self), id, depth + 1))
          }
        }
        let content = try tile.nestedContainer(keyedBy: Key.self, forKey: .content)
        let extras = try content.nestedContainer(keyedBy: Key.self, forKey: .extras)
        var at = try extras.nestedUnkeyedContainer(forKey: .at)
        let offset = try at.decode(Int.self), length = try at.decode(Int.self)
        // Offsets must be exact in the web viewer too. A GLB's own length is a u32.
        guard at.isAtEnd, (0..<(1 << 53)).contains(offset), length > 0, length <= UInt32.max
        else { throw Invalid.range }

        let error = try tile.decodeIfPresent(Double.self, forKey: .geometricError) ?? 0
        let gpu = try extras.decodeIfPresent(Double.self, forKey: .gpuBytes) ?? 0
        guard error.isFinite, gpu.isFinite, (0...Double(UInt32.max)).contains(gpu) else { throw Invalid.index }
        let pictures = try BlockPack.pictures(extras)
        let bytes = pictures.reduce(0.0) { $0 + $1.bytes(compressed: true) }
        blocks.append(Block(id: id, parent: parent, children: Array(firstChild..<queue.count),
          error: min(max(0, error), parent < 0 ? .infinity : blocks[parent].error),
          box: try BlockPack.bounds(tile), geometry: max(0, gpu - bytes), pictures: pictures,
          start: offset, length: length))
      }
    }
  }

  private static func pictures(_ extras: Object) throws -> [Block.Picture] {
    guard extras.contains(.textures) else { return [] }
    var list = try extras.nestedUnkeyedContainer(forKey: .textures)
    guard let count = list.count, count <= 64 else { throw Invalid.picture }
    var result = [Block.Picture]()
    while !list.isAtEnd {
      var row = try list.nestedUnkeyedContainer()
      let width = try row.decode(Int.self), height = try row.decode(Int.self)
      let kind = try row.decode(Block.Picture.Kind.self)
      guard row.isAtEnd, (1...16_384).contains(width), (1...16_384).contains(height) else { throw Invalid.picture }
      result.append(.init(width: width, height: height, kind: kind))
    }
    return result
  }

  private static func bounds(_ tile: Object) throws -> Block.Box {
    let volume = try tile.nestedContainer(keyedBy: Key.self, forKey: .boundingVolume)
    var box = try volume.nestedUnkeyedContainer(forKey: .box)
    guard box.count == 12 else { throw Invalid.box }
    let n = try (0..<12).map { _ in try box.decode(Double.self) }
    func half(_ k: Int) -> Double { abs(n[3 + k]) + abs(n[6 + k]) + abs(n[9 + k]) }
    // The GLB's (x, y, z) is (x, -z, y) in the tileset.
    let centre = SIMD3(n[0], n[2], -n[1]), extent = SIMD3(half(0), half(2), half(1))
    let low = centre - extent, high = centre + extent
    guard (0..<3).allSatisfy({ low[$0].isFinite && high[$0].isFinite }) else { throw Invalid.box }
    return Block.Box(low: low, high: high)
  }
}
