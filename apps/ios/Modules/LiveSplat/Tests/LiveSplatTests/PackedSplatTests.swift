import Foundation
import Testing
@testable import LiveSplat

@Test func packingPreservesPositionAndBoundsEveryCovarianceEntry() throws {
  #expect(MemoryLayout<PackedSplat>.stride == 32)
  #expect(MemoryLayout<PackedSplat>.offset(of: \.rgba) == 12)
  #expect(MemoryLayout<PackedSplat>.offset(of: \.scale) == 28)
  for size: Float in [0.000001, 0.25, 1, 350, 100_000] {
    let g = SavedGaussian(position: SIMD4(-4, 10000, 0.25, 1), color: SIMD4(0.2, 0.5, 0.99, 1),
      axisX: SIMD4(0.3, -0.4, 0, 0) * size, axisY: SIMD4(0.8, 0.6, 0, 0) * size,
      axisZ: SIMD4(0, 0, 0.003, 0) * size)
    let packed = try PackedSplat(g)
    #expect(packed.position == g.position.xyz3)
    for i in 0..<4 {
      #expect(abs(Double(packed.color[i]) - Double(g.color[i])) <= 0.5 / 255 + Double(Float.ulpOfOne))
    }
    let axes = [g.axisX, g.axisY, g.axisZ]
    // L entries are bounded by scale. Rounding to nearest binary16 has
    // absolute error <= 2^-11 there, plus Float evaluation of the factor.
    let e = 1.0 / 2048 + 32 * Double(Float.ulpOfOne)
    for i in 0..<3 {
      for j in 0..<3 {
        let expected = axes.reduce(0.0) { $0 + Double($1[i]) * Double($1[j]) }
        let actual = Double(meshDot(packed.row(i), packed.row(j)))
        #expect(abs(actual - expected) <= 3 * (2 * e + e * e) * pow(Double(packed.scale), 2))
      }
    }
  }
}

@Test func streamedReaderRejectsBadRecordsEvenNearTheEnd() throws {
  let g = try Gaussian(position: SplatVector(0,0,-1), scale: SplatVector(1,1,1),
    opacity: 0.8, color: SplatVector(1,0,0))
  var data = try SplatPLY.encode([g,g,g])
  data.replaceSubrange((data.count - 4)..., with: withUnsafeBytes(of: Float.nan) { Data($0) })
  #expect(throws: LiveSplatError.self) { try SavedSplat(data: data) }
}
