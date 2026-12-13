import Foundation
import Testing

@testable import LiveSplat

@Test func fiveMinuteGaussianReferenceKeepsCapacityAndFrameBudget() throws {
  var hash = GaussianVoxelHash(capacity: 1024)
  let seed = try #require(
    GaussianSeed.make(
      position: SplatVector(0, 0, -2), normal: SplatVector(0, 0, 1), depth: 2, focalPixels: 100,
      confidence: 2, color: .zero))
  let initialCells = hash.voxels.cells.count
  let initialSeeds = hash.seeds.count
  let start = DispatchTime.now().uptimeNanoseconds
  var order = (0..<128).map { GaussianSort.Entry(depth: Float($0 + 1), index: UInt32($0)) }
  // Same 3000-keyframe, 128-sample subset as the surfel regression. CPU reference
  // only: bounds fixed storage/work, never claims GPU fps or a resident-memory measurement.
  for epoch in 1...3000 {
    for i in 0..<128 {
      var g = seed
      g.parameters[0] = Double((epoch * 128 + i) % 10000) / 10
      hash.fuse(g, depth: 2, confidence: 2, epoch: UInt32(epoch))
    }
    GaussianSort.sort(&order)
    #expect(hash.voxels.cells.count == initialCells && hash.seeds.count == initialSeeds)
  }
  let seconds = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e9
  #expect(hash.voxels.count == 1024)
  print("Gaussian CPU mean seconds/keyframe=\(seconds / 3000)")
  #if os(iOS) && !targetEnvironment(simulator)
    #expect(seconds / 3000 < 0.008)
  #endif
}
