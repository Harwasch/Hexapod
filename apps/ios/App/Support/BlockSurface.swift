import Foundation

extension Block.Picture {
  func accepts(width: Int, height: Int, format: UInt, allocated: Int) -> Bool {
    // MTLPixelFormat EAC_RGBA8, ETC2_RGB8 and ASTC_4x4 (linear and sRGB).
    kind == .ktx2 && width == self.width && height == self.height
      && [178, 179, 180, 181, 186, 204].contains(format) && allocated > 0 && allocated <= allocation
  }
}

/// GLTFKit2 packs each accessor tightly. Check what SceneKit actually received,
/// since failed meshopt decodes can leave zero-filled sources and indices.
struct BlockSurface {
  private var low = SIMD3<Float>(repeating: .infinity)
  private var high = SIMD3<Float>(repeating: -.infinity)
  private var bytes = 0

  mutating func add(points: Data, uv: Data, indices: Data, stride: Int,
    transform: PlaceModelGeometry.Transform) -> Bool {
    let count = points.count / 12
    guard count >= 3, count * 12 == points.count, uv.count == count * 8, uv.contains(where: { $0 != 0 }),
      [1, 2, 4].contains(stride), !indices.isEmpty, indices.count % (stride * 3) == 0 else { return false }
    bytes += points.count + uv.count + indices.count
    return points.withUnsafeBytes { vertices in
      indices.withUnsafeBytes { order in
        func point(_ index: Int) -> SIMD3<Float>? {
          let at = index * stride
          var id = Int(order[at])
          for i in 1..<stride { id |= Int(order[at + i]) << (8 * i) }
          guard id < count else { return nil }
          func component(_ n: Int) -> Float {
            vertices.loadUnaligned(fromByteOffset: id * 12 + n * 4, as: Float.self)
          }
          let p = transform.apply(SIMD3(component(0), component(1), component(2)))
          guard p.x.isFinite, p.y.isFinite, p.z.isFinite else { return nil }
          low = low.replacing(with: p, where: p .< low)
          high = high.replacing(with: p, where: p .> high)
          return p
        }
        var triangle = false
        for i in Swift.stride(from: 0, to: indices.count / stride, by: 3) {
          guard let a = point(i), let b = point(i + 1), let c = point(i + 2) else { return false }
          let u = b - a, v = c - a
          if u.x * v.y != u.y * v.x || u.y * v.z != u.z * v.y || u.x * v.z != u.z * v.x { triangle = true }
        }
        return triangle
      }
    }
  }

  func agrees(with block: Block) -> Bool {
    // The producer pads flat axes by 0.1 mm and rounds positions on a shared grid.
    // Simplification can also remove an extremum by one geometric error.
    let margin = 0.002 + min(0.05, block.error)
    return bytes > 0 && bytes <= block.meshBytes && (0..<3).allSatisfy {
      abs(Double(low[$0]) - block.box.low[$0]) <= margin &&
        abs(Double(high[$0]) - block.box.high[$0]) <= margin
    }
  }
}
