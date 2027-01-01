import Foundation

extension Block.Picture {
  // Both ASTC 4x4 and ETC2 with alpha use 16 bytes per tile, even for the last 1x1 mip.
  var levels: Int {
    var w = width, h = height, size = 0
    while true {
      size += kind == .ktx2 ? ((w + 3) / 4) * ((h + 3) / 4) * 16 : w * h * 4
      if w == 1 && h == 1 { return size }
      w = max(1, w / 2)
      h = max(1, h / 2)
    }
  }

  // Allow for Metal's layout and alignment. Check allocatedSize before accepting the node.
  var allocation: Int { levels + (64 << 10) }
}

extension Block {
  // The producer rounds geometry + estimated mip bytes to the nearest byte.
  var meshBytes: Int { Int(ceil(geometry)) }

  // GLTFPackedDataForAccessor backs SCNGeometrySource with NSData. Metal gets its own copy.
  var residentBytes: Int { 2 * meshBytes + pictures.reduce(0) { $0 + $1.allocation } }

  // GLB, BIN, image subdata and libktx input. Allow decoded meshopt storage
  // and a copy, plus inflated UASTC and transcoded output beside the Metal texture.
  var readBytes: Int {
    residentBytes + 4 * length + 2 * meshBytes + 2 * pictures.reduce(0) { $0 + $1.levels }
  }
}
