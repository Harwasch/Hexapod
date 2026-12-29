import Foundation

/// Only Swift admits looks. Metal receives the resulting clear times and these
/// constants verbatim, so no second distance, incidence or blur test can drift.
public enum CoverageAppearance {
  public static let fadeSeconds: Float = 0.25
  public static let luma = SIMD4<Float>(0.2126, 0.7152, 0.0722, 0.76)
  public static func opacity(age: Float) -> Float {
    let t = min(1, max(0, age / fadeSeconds))
    return 1 - t * t * (3 - 2 * t)
  }
  public static func colour(_ camera: SIMD3<Float>, opacity: Float) -> SIMD3<Float> {
    let grey = meshDot(camera, luma.xyz3) * luma.w
    if opacity >= 1 { return SIMD3(repeating: grey) }
    if opacity <= 0 { return camera }
    return camera + (SIMD3(repeating: grey) - camera) * opacity
  }
}

struct CoverageUniforms {
  let timing: SIMD4<Float>
  let grid: SIMD4<UInt32>

  init(time: Double, origin: Double, slotCount: Int) {
    timing = SIMD4(Float(time - origin), CoverageAppearance.fadeSeconds, 1 / ScanCoverage.cellMetres,
      ScanDepth.maximumDepth)
    let hash = ScanCoverage.hashFactors
    grid = SIMD4(UInt32(slotCount - 1), UInt32(hash.x), UInt32(hash.y), UInt32(hash.z))
  }
}
