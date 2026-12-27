import Foundation
import LiveSplat

/// A whole anchor or a self-contained range of triangles. The worst case for
/// a range is three unique vertices per triangle, including boundary vertices.
struct MeshBatch {
  struct ID: Hashable {
    let anchor: UUID
    let firstFace: Int?
  }
  let id: ID
  let faces: Range<Int>?
  let vertexCost: Int

  static func batches(anchor: UUID, vertices: Int, faces: Int) -> [Self] {
    guard vertices > 0, faces > 0 else { return [] }
    if vertices <= MeshBudget.limit && faces <= vertices * 4 {
      return [Self(id: ID(anchor: anchor, firstFace: nil), faces: nil, vertexCost: vertices)]
    }
    let step = MeshBudget.limit / 3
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

/// Preserve the next turn by identity even when ARFrame reorders its anchors.
struct MeshBudget {
  static let limit = 16_384
  private var order: [MeshBatch.ID] = []
  /// Vertex cost per turn. The coverage fade refresh uses its own, larger instance.
  let limit: Int
  init(limit: Int = MeshBudget.limit) { self.limit = limit }

  mutating func take(_ batches: [MeshBatch]) -> [MeshBatch] {
    let live = Dictionary(batches.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
    order.removeAll { live[$0] == nil }
    var queued = Set(order)
    order.append(contentsOf: batches.map(\.id).filter { queued.insert($0).inserted })
    var remaining = limit
    var selected: [MeshBatch] = []
    for id in order {
      guard let batch = live[id], batch.vertexCost <= remaining else { break }
      remaining -= batch.vertexCost
      selected.append(batch)
    }
    order.removeFirst(selected.count)
    order.append(contentsOf: selected.map(\.id))
    return selected
  }
}
