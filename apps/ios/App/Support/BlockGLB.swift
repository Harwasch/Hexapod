import Foundation

/// Bound the allocations made before we can inspect a SceneKit node. Only accept
/// detail_blocks.py's one atlas, indexed triangles and packed float positions/UVs.
private struct BlockGLB: Decodable {
  struct Buffer: Decodable {
    let byteLength: Int
    let uri: String?
  }
  struct Compression: Decodable {
    let buffer, byteLength, byteStride, count: Int
    let byteOffset: Int?
    let mode, filter: String?
  }
  struct View: Decodable {
    struct Extensions: Decodable { let EXT_meshopt_compression: Compression? }
    let buffer, byteLength: Int
    let byteOffset, byteStride: Int?
    let extensions: Extensions?
  }
  struct Image: Decodable {
    let bufferView: Int
    let mimeType: String
    let uri: String?
  }
  struct Accessor: Decodable {
    let bufferView, componentType, count: Int
    let byteOffset: Int?
    let type: String
    let sparse: Bool?
  }
  let buffers: [Buffer], bufferViews: [View], images: [Image], accessors: [Accessor]
  let meshes: [PlaceModelGeometry.File.Mesh]

  func fits(_ block: Block, bin: Data) -> Bool {
    guard (1...2).contains(buffers.count), buffers[0].byteLength <= bin.count,
      buffers.allSatisfy({ $0.uri == nil && $0.byteLength > 0 }),
      buffers.dropFirst().allSatisfy({ $0.byteLength <= block.meshBytes + 16 }),
      images.count == 1, images[0].mimeType == "image/ktx2", images[0].uri == nil,
      block.pictures.count == 1, let picture = block.pictures.first, picture.kind == .ktx2,
      bufferViews.indices.contains(images[0].bufferView), bufferViews.count <= 8,
      meshes.count == 1, meshes[0].primitives.count == 1, let part = meshes[0].primitives.first,
      (part.mode ?? 4) == 4, let index = part.indices, let position = part.attributes["POSITION"],
      let uv = part.attributes["TEXCOORD_0"], part.attributes.count == 2, accessors.count == 3,
      Set([index, position, uv]) == Set(accessors.indices) else { return false }

    func contains(_ offset: Int, _ size: Int, _ limit: Int) -> Bool {
      size > 0 && size <= limit && offset >= 0 && offset <= limit - size
    }
    var decoded = 0
    for (i, view) in bufferViews.enumerated() {
      let at = view.byteOffset ?? 0
      guard buffers.indices.contains(view.buffer), contains(at, view.byteLength, buffers[view.buffer].byteLength)
      else { return false }
      if i == images[0].bufferView {
        guard view.buffer == 0, view.extensions?.EXT_meshopt_compression == nil,
          picture.matches(bin.dropFirst(at).prefix(view.byteLength)) else { return false }
      } else if let c = view.extensions?.EXT_meshopt_compression {
        let offset = c.byteOffset ?? 0
        guard c.buffer == 0, contains(offset, c.byteLength, buffers[0].byteLength),
          (1...256).contains(c.byteStride), c.count > 0, c.count <= block.meshBytes,
          c.count * c.byteStride == view.byteLength, (c.filter ?? "NONE") == "NONE" else { return false }
        let tag = bin[bin.startIndex + offset]
        switch c.mode {
        case "ATTRIBUTES":
          guard tag == 0xa0, c.byteStride % 4 == 0, c.byteLength > c.byteStride else { return false }
        case "TRIANGLES":
          guard tag == 0xe1, c.count % 3 == 0, [2, 4].contains(c.byteStride),
            c.byteLength >= 17 + c.count / 3 else { return false }
        default: return false
        }
        decoded += view.byteLength
        guard decoded <= block.meshBytes + 16 else { return false }
      } else if view.buffer != 0 { return false }
    }

    var size = 0
    for (i, a) in accessors.enumerated() {
      guard a.count > 0, a.count <= block.meshBytes, bufferViews.indices.contains(a.bufferView),
        a.bufferView != images[0].bufferView, a.sparse == nil else { return false }
      let view = bufferViews[a.bufferView]
      let width: Int
      if i == index {
        guard a.type == "SCALAR", [5123, 5125].contains(a.componentType), a.count % 3 == 0,
          view.byteStride == nil else { return false }
        width = a.componentType == 5123 ? 2 : 4
      } else {
        guard a.componentType == 5126, a.type == (i == position ? "VEC3" : "VEC2"),
          a.count == accessors[position].count else { return false }
        width = i == position ? 12 : 8
      }
      let stride = view.byteStride ?? width
      guard (width...256).contains(stride),
        contains(a.byteOffset ?? 0, (a.count - 1) * stride + width, view.byteLength) else { return false }
      size += stride * a.count
    }
    return size <= block.meshBytes
  }
}

private extension Data {
  func word(_ at: Int) -> Int {
    (0..<4).reduce(0) { $0 | Int(self[startIndex + at + $1]) << (8 * $1) }
  }
}

private extension Block.Picture {
  func matches(_ data: Data) -> Bool {
    guard data.count >= 80, data.starts(with: [0xab, 75, 84, 88, 32, 50, 48, 0xbb, 13, 10, 26, 10]),
      data.word(12) == 0, data.word(20) == width, data.word(24) == height,
      data.word(28) == 0, data.word(32) == 0, data.word(36) == 1 else { return false }
    let count = data.word(40)
    guard count > 0, count <= Int.bitWidth - max(width, height).leadingZeroBitCount,
      80 + 24 * count <= data.count else { return false }
    var inflated = 0
    for i in 0..<count {
      let at = 80 + 24 * i
      let end = data.word(at) + data.word(at + 8)
      inflated += data.word(at + 16)
      guard data.word(at + 4) == 0, data.word(at + 12) == 0, end <= data.count,
        data.word(at + 20) == 0, inflated <= levels else { return false }
    }
    return true
  }
}

extension Block {
  func accepts(_ glb: Data) -> Bool {
    guard glb.count == length, glb.count >= 28, glb.word(0) == 0x4654_6c67, glb.word(4) == 2,
      glb.word(8) == length, glb.word(16) == 0x4e4f_534a else { return false }
    let head = glb.word(12)
    guard head <= 64 << 10, head + 28 <= length, glb.word(head + 24) == 0x004e_4942,
      glb.word(head + 20) + head + 28 == length,
      let file = try? JSONDecoder().decode(BlockGLB.self, from: glb.dropFirst(20).prefix(head)) else { return false }
    return file.fits(self, bin: glb.dropFirst(head + 28))
  }
}
