import Foundation
import LiveSplat
import Testing
@testable import AppSupport

@Test func largeAnchorsSplitIntoBoundedShutterBatches() {
  let batches = MeshBatch.batches(anchor: UUID(), vertices: 16_386, faces: 32_000)
  #expect(batches.count > 1 && batches.allSatisfy { $0.vertexCost <= MeshBatch.limit })
  #expect(batches.flatMap { Array($0.faces!) } == Array(0..<32_000))
}

@Test func splitTrianglesKeepTheOriginalVertexAndNormalIndices() {
  let batch = MeshBatch.compact(20..<22) { i in
    ScanMesh.Face(i == 20 ? SIMD3(20_000, 1, 3) : SIMD3(3, 1, 40_000), classification: 2)
  }
  #expect(batch.indices == [20_000, 1, 3, 40_000])
  #expect(batch.faces.map(\.indices) == [SIMD3(0, 1, 2), SIMD3(2, 1, 3)])
  #expect(batch.faces.allSatisfy { $0.classification == 2 })
}
