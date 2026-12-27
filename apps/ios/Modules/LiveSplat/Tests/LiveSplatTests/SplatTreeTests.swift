import Foundation
import Testing
@testable import LiveSplat

func testPoint(_ p: SIMD3<Float>) throws -> PackedSplat {
  try PackedSplat(SavedGaussian(position: SIMD4(p, 1), color: SIMD4(1,0,0,0.8),
    axisX: SIMD4(0.01,0,0,0), axisY: SIMD4(0,0.01,0,0), axisZ: SIMD4(0,0,0.01,0)))
}

func tempCache() -> URL {
  FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
}

@Test func octreeKeepsLeavesAndMergesSpatialNeighbours() throws {
  let file = tempCache()
  defer { try? FileManager.default.removeItem(at: file) }
  let tree = try SplatTree.build(at: file, leafSize: 4) { emit in
    for x: Float in [-1, -0.99, 0.99, 1] {
      for y: Float in [-1, 1] { try emit(testPoint(SIMD3(x, y, -1))) }
    }
  }
  let root = tree.nodes[0]
  #expect(root.children.count == 4)
  #expect(root.count == 4)
  #expect(root.children.reduce(0) { $0 + tree.nodes[$1].count } == 8)
  let first = tree.point(at: root.start)
  #expect(first.position == SIMD3(-0.995, -1, -1))
  #expect(first.row(0).x > 0.01)
  #expect(tree.hit(eye: SIMD3(1,1,0), ray: SIMD3(0,0,-1), cuts: [])?.z == -1)
}

@Test func cacheTracksContentAndPlacementAndRebuildsAfterTruncation() throws {
  let file = tempCache()
  defer { try? FileManager.default.removeItem(at: file) }
  func open(_ z: Double, _ frame: CloudSplatFrame? = nil) throws -> SplatTree {
    let g = try Gaussian(position: SplatVector(1,2,z), scale: SplatVector(1,1,1),
      opacity: 0.8, color: SplatVector(1,0,0))
    return try SplatTree.open(data: SplatPLY.encode([g]), cloud: frame, cache: file)
  }
  let old = try open(3)
  #expect(!old.reused)
  #expect(try open(3).reused)
  #expect(try open(4).center == SIMD3(1,2,4))
  #expect(try open(4, CloudSplatFrame(catalog: nil)).center == SIMD3(1,4,-2))
  #expect(old.point(at: 0).position == SIMD3(1,2,3))
  try Data([0]).write(to: file, options: .atomic)
  #expect(try !open(4).reused)
}
