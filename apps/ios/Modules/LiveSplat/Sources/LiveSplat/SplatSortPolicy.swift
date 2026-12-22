import Foundation

/// Sorting depends on the view's depth direction. Translation adds the same
/// depth offset to every point and cannot change order. Three degrees amortizes
/// slow orbit sorting without accumulating drift: compare to the last sorted view.
public enum SplatSortPolicy {
  public static func direction(viewRows: [Float]) -> SIMD3<Float>? {
    guard viewRows.count == 16 else { return nil }
    let direction = SIMD3(viewRows[8], viewRows[9], viewRows[10])
    let squared = direction.x * direction.x + direction.y * direction.y + direction.z * direction.z
    guard squared.isFinite, squared > 0 else { return nil }
    return direction / sqrt(squared)
  }
  public static func shouldSort(previous: SIMD3<Float>?, viewRows: [Float]) -> Bool {
    guard let current = direction(viewRows: viewRows) else { return false }
    guard let previous else { return true }
    let dot = previous.x * current.x + previous.y * current.y + previous.z * current.z
    let threshold: Float = cos(3 * Float.pi / 180)
    return dot < threshold
  }
}

/// Portable reference for CPU correctness and timing comparisons. Both viewers use Metal.
/// At 16 bytes per point this replaces the 80-byte CPU Gaussian copy.
public struct SavedSplatSortData: Sendable {
  private let positions: [SIMD3<Float>]
  public let center: SIMD3<Float>
  public let radius: Float
  public init(scene: SavedSplat) {
    var positions: [SIMD3<Float>] = []
    positions.reserveCapacity(scene.gaussians.count)
    for gaussian in scene.gaussians {
      let point = gaussian.position
      positions.append(SIMD3(point.x, point.y, point.z))
    }
    self.positions = positions
    center = scene.center
    radius = scene.radius
  }
  public func sortedIndices(viewRows: [Float]) -> Data {
    guard viewRows.count == 16 else { return Data() }
    // Stable LSD radix sort of IEEE-754 depth. Flip the sign bit for
    // positives and invert negatives to give UInt32 the same ordering.
    var order: [SIMD2<UInt32>] = []
    order.reserveCapacity(positions.count)
    for i in positions.indices {
      let p = positions[i]
      let z = p.x*viewRows[8] + p.y*viewRows[9] + p.z*viewRows[10]
      let bits = z == 0 ? UInt32(0) : z.bitPattern
      order.append(SIMD2(bits ^ (bits >> 31 == 0 ? 0x80000000 : 0xffffffff), UInt32(i)))
    }
    var other = Array(repeating: SIMD2<UInt32>.zero, count: positions.count)
    for shift in [0, 11, 22] {
      var offsets = Array(repeating: 0, count: 2048)
      for item in order { offsets[Int((item.x >> shift) & 2047)] += 1 }
      var start = 0
      for i in offsets.indices {
        let length = offsets[i]
        offsets[i] = start
        start += length
      }
      for item in order {
        let key = Int((item.x >> shift) & 2047)
        other[offsets[key]] = item
        offsets[key] += 1
      }
      swap(&order, &other)
    }
    return order.map(\.y).withUnsafeBytes { Data($0) }
  }

  /// A narrow pick cone, evaluated only on double-tap, off the main actor.
  public func hit(eye: SIMD3<Float>, ray: SIMD3<Float>, cuts: [RoomSlab]) -> SIMD3<Float>? {
    var nearest = Float.infinity
    var hit: SIMD3<Float>?
    for p in positions {
      let d = p - eye
      let t = meshDot(d,ray)
      guard t > 0, t < nearest else { continue }
      let offset = d - ray*t
      guard meshDot(offset,offset) < t*t*0.0004, !cuts.contains(where: { $0.contains(p) }) else { continue }
      nearest = t
      hit = p
    }
    return hit
  }
}
