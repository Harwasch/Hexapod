import Foundation

/// Bound the allocations made before we can inspect a SceneKit node.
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
    let uri: String?
  }
  struct Accessor: Decodable {
    let bufferView, componentType, count: Int
    let byteOffset: Int?
    let type: String
    struct Sparse: Decodable {}
    let sparse: Sparse?
  }
  let buffers: [Buffer], bufferViews: [View], images: [Image], accessors: [Accessor]
  let meshes: [PlaceModelGeometry.File.Mesh]

  private func contains(_ offset: Int, _ size: Int, _ limit: Int) -> Bool {
    size > 0 && size <= limit && offset >= 0 && offset <= limit - size
  }

  func fits(_ block: Block, bin: Data) -> Bool {
    guard let binBuffer = buffers.first, binBuffer.byteLength <= bin.count,
      buffers.allSatisfy({ $0.uri == nil && $0.byteLength > 0 }),
      images.count == 1, images[0].uri == nil, bufferViews.indices.contains(images[0].bufferView),
      block.pictures.count == 1, let picture = block.pictures.first, picture.kind == .ktx2 else { return false }
    var fallback = block.meshBytes + 16
    for buffer in buffers.dropFirst() {
      guard buffer.byteLength <= fallback else { return false }
      fallback -= buffer.byteLength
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
          c.count * c.byteStride == view.byteLength else { return false }
        let tag = bin[bin.startIndex + offset]
        switch c.mode {
        case "ATTRIBUTES":
          guard tag == 0xa0, c.byteStride % 4 == 0, c.byteLength > c.byteStride else { return false }
          // The native filter routines assert these strides.
          if c.filter == "OCTAHEDRAL", ![4, 8].contains(c.byteStride) { return false }
          if c.filter == "QUATERNION", c.byteStride != 8 { return false }
        case "TRIANGLES":
          guard tag == 0xe1, c.count % 3 == 0, [2, 4].contains(c.byteStride),
            c.byteLength >= 17 + c.count / 3 else { return false }
        case "INDICES":
          guard tag == 0xd1, [2, 4].contains(c.byteStride), c.byteLength > c.count else { return false }
          // The native sequence decoder reads until each integer terminates.
          var remaining = c.count, width = 0
          for byte in bin.dropFirst(offset + 1).prefix(c.byteLength - 1) {
            width += 1
            if width == 5 && byte > 15 { return false }
            if byte < 128 {
              width = 0
              remaining -= 1
              if remaining == 0 { break }
            }
          }
          guard remaining == 0 else { return false }
        default: return false
        }
        decoded += view.byteLength
        guard decoded <= block.meshBytes + 16 else { return false }
      } else if view.buffer != 0 { return false }
    }

    return meshFits(block.meshBytes)
  }

  // GLTFKit2 packs each primitive's attributes separately, expanding most to
  // floats. Charge each use, including extra attributes we discard after loading.
  private func meshFits(_ budget: Int) -> Bool {
    var room = budget
    func charge(_ id: Int, indices: Bool, vertices: Int) -> Bool {
      guard accessors.indices.contains(id) else { return false }
      let a = accessors[id]
      guard a.count > 0, a.count <= room, bufferViews.indices.contains(a.bufferView),
        a.bufferView != images[0].bufferView, a.sparse == nil else { return false }
      let view = bufferViews[a.bufferView]
      let components: Int
      switch a.type {
      case "SCALAR": components = 1
      case "VEC2": components = 2
      case "VEC3": components = 3
      case "VEC4": components = 4
      default: return false
      }
      let bytes: Int
      switch a.componentType {
      case 5120, 5121: bytes = 1
      case 5122, 5123: bytes = 2
      case 5125, 5126: bytes = 4
      default: return false
      }
      let width = components * bytes, stride = view.byteStride ?? width
      guard (width...256).contains(stride),
        contains(a.byteOffset ?? 0, (a.count - 1) * stride + width, view.byteLength) else { return false }
      if indices {
        guard components == 1, [5121, 5123, 5125].contains(a.componentType), a.count % 3 == 0,
          view.byteStride == nil else { return false }
        room -= a.count * max(2, bytes)
      } else {
        guard a.count == vertices else { return false }
        room -= a.count * components * 4
      }
      return room >= 0
    }

    for mesh in meshes {
      for part in mesh.primitives {
        guard (part.mode ?? 4) == 4, let position = part.attributes["POSITION"],
          accessors.indices.contains(position), accessors[position].type == "VEC3" else { return false }
        let vertices = accessors[position].count
        for (name, id) in part.attributes {
          guard charge(id, indices: false, vertices: vertices) else { return false }
          if name.hasPrefix("TEXCOORD_"), accessors[id].type != "VEC2" { return false }
        }
        if let index = part.indices {
          guard charge(index, indices: true, vertices: vertices) else { return false }
        } else {
          // SceneKit's importer generates sequential UInt32 indices.
          room -= vertices * 4
          guard vertices % 3 == 0, room >= 0 else { return false }
        }
      }
    }
    return room < budget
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
