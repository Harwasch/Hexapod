/// Immutable snapshot shared by every Model draw. Metal reads int4 with
/// the signed key in xyz and one state byte in w (zero means empty).
struct MeshCellTable {
  private(set) var slots: [SIMD4<Int32>]

  // Keep in sync with modelFade in ScanMesh.metal. Wrap modulo 2^32.
  static func hash(_ key: SIMD3<Int32>) -> UInt32 {
    UInt32(bitPattern: (key.x &* 73856093) ^ (key.y &* 19349663) ^ (key.z &* 83492791))
  }

  init(_ coverage: MeshCoverage) {
    var size = 16
    while size < 2 * coverage.cells.count { size *= 2 }
    slots = Array(repeating: .zero, count: size)
    for cell in coverage.cells.values where cell.stillCount > 0 {
      let count = UInt8(min(3, cell.stillCount))
      let state = count | (cell.separated ? 4 : 0) | ((cell.filledBins & 1) << 3)
      let key = cell.key
      var i = Int(Self.hash(key)) & (size - 1)
      while slots[i].w != 0 { i = (i + 1) & (size - 1) }
      slots[i] = SIMD4(key, Int32(state))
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
