import Foundation
import Testing
@testable import LiveSplat

@Test func meshRuleFadesOnlyWhenBothScoresImprove() {
  let rule = MeshCoverageRule()
  #expect(rule.voxel == 0.05 && rule.stripeWidth == 7 && rule.stripeAlpha == 0.85)
  #expect(rule.key(SIMD3(-0.001, 0.049, 0.05)) == SIMD3(-1, 0, 1))
  #expect(rule.weight(distance: 1.5, cosine: 0.5) == 1)
  #expect(rule.weight(distance: 2, cosine: 1) == 0.5)
  #expect(rule.weight(distance: 2.5, cosine: 1) == 0)
  #expect(rule.weight(distance: 3, cosine: 1) == 0)
  #expect(rule.weight(distance: 1, cosine: 0.49) == 0)
  #expect(rule.opacity(weightedViews: 100, spreadDegrees: 0) == 1)
  #expect(rule.opacity(weightedViews: 3, spreadDegrees: 12.5) == 0.5)
  #expect(rule.opacity(weightedViews: 0.75, spreadDegrees: 25) == 0.75)
  #expect(rule.opacity(weightedViews: 3, spreadDegrees: 25) == 0)
  #expect(rule.opacity(weightedViews: 10, spreadDegrees: 90) == 0)
}

@Test func meshRemeshingSeamsSharpnessAndPairwiseSpread() throws {
  var map = MeshCoverage()
  let n = SIMD3<Float>(0, 0, 1)
  func sample(_ t: Double, _ ray: SIMD3<Float>, _ steady: Bool = true, _ angular: Bool = true,
    point: SIMD3<Float> = .zero) -> Float {
    map.observe(point: point, normal: n, camera: point + ray, time: t, steady: steady, angularOK: angular)
  }
  #expect(sample(0, n, false) == 1)
  #expect(sample(1, n, true, false) == 1)
  #expect(sample(2, -n) == 1)
  #expect(sample(3, n * 2) == 1)
  #expect(sample(3, n, point: SIMD3(0.01, 0, 0)) == 1)
  #expect(map.cells.count == 1)
  #expect(map.cells[.zero]?.weightedViews == 0.5)
  #expect(sample(4, n) == 1)
  #expect(sample(5, SIMD3(0, 0.3, 1)) > 0)
  #expect(sample(6, SIMD3(0, -0.3, 1)) == 0)
  let cell = try #require(map.cells[.zero])
  #expect(cell.weightedViews == 3.5 && cell.spreadDegrees > 30)
  #expect(cell.centre == SIMD3(repeating: 0.025) && cell.normal == n)
}

@Test func meshCoverageStoragePlateaus() {
  var rule = MeshCoverageRule()
  rule.capacity = 100
  rule.directionLimit = 4
  var map = MeshCoverage(rule: rule)
  for frame in 0..<300 {
    for i in 0..<128 {
      let p = SIMD3(Float(i) / 10, 0, 0)
      let n = SIMD3<Float>(0, 0, 1)
      map.observe(point: p, normal: n, camera: p+n, time: Double(frame), steady: true, angularOK: true)
    }
  }
  #expect(map.cells.count == 100)
  #expect(map.cells[.zero]?.weightedViews == 300)
  #expect(map.cells[.zero]?.spreadDegrees == 0)
}
