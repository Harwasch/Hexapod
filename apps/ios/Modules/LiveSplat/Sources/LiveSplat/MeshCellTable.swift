import Foundation

/// Immutable snapshot shared by every Model draw. Metal reads int4 with
/// the signed key in xyz and one state byte in w (zero means empty).
struct MeshCellTable {
  private(set) var slots: [SIMD4<Int32>]

  // Keep in sync with modelFade in ScanMesh.metal. Wrap modulo 2^32.
  static func hash(_ key: SIMD3<Int32>) -> UInt32 {
    UInt32(bitPattern: (key.x &* 73856093) ^ (key.y &* 19349663) ^ (key.z &* 83492791))
  }

  static func shaderHash(_ key: SIMD3<Int32>) -> UInt32 {
    let x = UInt32(bitPattern: key.x), y = UInt32(bitPattern: key.y), z = UInt32(bitPattern: key.z)
    return x &* 73856093 ^ y &* 19349663 ^ z &* 83492791
  }

  init(_ coverage: MeshCoverage, creditedAt: Double? = nil) {
    var size = 16
    while size < 2 * coverage.cells.count { size *= 2 }
    slots = Array(repeating: .zero, count: size)
    for cell in coverage.cells.values where cell.stillCount > 0 {
      let count = UInt8(min(3, cell.stillCount))
      let state = count | (cell.separated ? 4 : 0) | ((cell.filledBins & 1) << 3)
      let key = cell.key
      var i = Int(Self.hash(key)) & (size - 1)
      while slots[i].w != 0 { i = (i + 1) & (size - 1) }
      slots[i] = SIMD4(key, Int32(state) | (cell.epoch == creditedAt ? 16 : 0))
    }
  }

  func state(_ key: SIMD3<Int32>) -> UInt8 {
    var i = Int(Self.hash(key)) & (slots.count - 1)
    while slots[i].w != 0 {
      let entry = slots[i]
      if SIMD3(entry.x, entry.y, entry.z) == key { return UInt8(entry.w) }
      i = (i + 1) & (slots.count - 1)
    }
    return 0
  }
}

extension MeshCoverage {
  /// CPU reference for the actual uploaded int4 slots and Metal's unsigned
  /// arithmetic. Keep independent of Swift's signed insertion hash.
  public func modelFade(at world: SIMD3<Float>) -> Float {
    let slots = MeshCellTable(self).slots
    let mask = UInt32(slots.count - 1)
    let scaled = world * (1 / rule.voxel)
    let key = SIMD3(Int32(floor(scaled.x)), Int32(floor(scaled.y)), Int32(floor(scaled.z)))
    var slot = MeshCellTable.shaderHash(key) & mask
    for _ in slots.indices {
      let value = slots[Int(slot)]
      if value.w == 0 { break }
      if SIMD3(value.x, value.y, value.z) == key { return value.w == 15 ? 0 : 0.5 }
      slot = (slot + 1) & mask
    }
    return 1
  }
}
