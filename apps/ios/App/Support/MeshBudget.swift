import Foundation
import LiveSplat

/// A whole anchor or a self-contained range of triangles. The worst case for
/// a range is three unique vertices per triangle, including boundary vertices.
struct MeshBatch {
  static let limit = 16_384
  struct ID: Hashable {
    let anchor: UUID
    let firstFace: Int?
  }
  let id: ID
  let faces: Range<Int>?
  let vertexCost: Int

  static func batches(anchor: UUID, vertices: Int, faces: Int) -> [Self] {
    guard vertices > 0, faces > 0 else { return [] }
    if vertices <= limit && faces <= vertices * 4 {
      return [Self(id: ID(anchor: anchor, firstFace: nil), faces: nil, vertexCost: vertices)]
    }
    let step = limit / 3
    return stride(from: 0, to: faces, by: step).map { start in
      let range = start..<min(start + step, faces)
      return Self(id: ID(anchor: anchor, firstFace: start), faces: range, vertexCost: range.count * 3)
    }
  }

  /// Remap each triangle and remember the original indices for both positions and normals.
  static func compact(
    _ range: Range<Int>, face: (Int) -> ScanMesh.Face?
  ) -> (indices: [Int], faces: [ScanMesh.Face]) {
    var local: [UInt32: UInt32] = [:]
    var indices: [Int] = []
    func vertex(_ i: UInt32) -> UInt32 {
      if let index = local[i] { return index }
      let index = UInt32(indices.count)
      indices.append(Int(i))
      local[i] = index
      return index
    }
    let faces = range.compactMap { i -> ScanMesh.Face? in
      guard let triangle = face(i) else { return nil }
      let v = triangle.indices
      return ScanMesh.Face(SIMD3(vertex(v.x), vertex(v.y), vertex(v.z)),
        classification: triangle.classification)
    }
    return (indices, faces)
  }
}
