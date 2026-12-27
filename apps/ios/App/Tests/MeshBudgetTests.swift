import Foundation
import LiveSplat
import Testing
@testable import AppSupport

@Test func everyAnchorGetsATurnWithinTheVertexBudget() {
  var budget = MeshBudget()
  let large = UUID(), first = UUID(), second = UUID()
  let a = MeshBatch.batches(anchor: first, vertices: 10_000, faces: 15_000)
  let b = MeshBatch.batches(anchor: second, vertices: 10_000, faces: 15_000)
  let c = MeshBatch.batches(anchor: large, vertices: 16_386, faces: 32_000)
  var served = Set<MeshBatch.ID>()
  for turn in 0..<(2 + c.count) {
    let order = turn.isMultiple(of: 2) ? a + b + c : b + a + c
    let selected = budget.take(order)
    #expect(selected.reduce(0) { $0 + $1.vertexCost } <= 16_384)
    served.formUnion(selected.map(\.id))
  }
  #expect(served.contains(a[0].id))
  #expect(served.contains(b[0].id))
  #expect(c.count > 1 && c.allSatisfy { served.contains($0.id) })
  #expect(c.flatMap { Array($0.faces!) } == Array(0..<32_000))
  #expect(budget.take([]).isEmpty)
  #expect(budget.take(b).map(\.id) == [b[0].id])
}

@Test func splitTrianglesKeepTheOriginalVertexAndNormalIndices() {
  let batch = MeshBatch.compact(20..<22) { i in
    ScanMesh.Face(i == 20 ? SIMD3(20_000, 1, 3) : SIMD3(3, 1, 40_000), classification: 2)
  }
  #expect(batch.indices == [20_000, 1, 3, 40_000])
  #expect(batch.faces.map(\.indices) == [SIMD3(0, 1, 2), SIMD3(2, 1, 3)])
  #expect(batch.faces.allSatisfy { $0.classification == 2 })
}

@Test func duplicateMeshBatchHasOnlyOneTurn() {
  var budget = MeshBudget()
  let batches = MeshBatch.batches(anchor: UUID(), vertices: 3, faces: 1)
  #expect(budget.take(batches + batches).count == 1)
}
