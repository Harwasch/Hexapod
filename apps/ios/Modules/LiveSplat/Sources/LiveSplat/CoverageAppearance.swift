import Foundation

/// Only Swift admits looks. Metal receives the resulting clear times and these
/// constants verbatim, so no second distance, incidence or blur test can drift.
public enum CoverageAppearance {
  public static let fadeSeconds: Float = 0.25
  public static let luma = SIMD4<Float>(0.2126, 0.7152, 0.0722, 0.76)
  static let wash: Float = 0.15
  public static func opacity(age: Float) -> Float {
    let t = min(1, max(0, age / fadeSeconds))
    return 1 - t * t * (3 - 2 * t)
  }
  public static func colour(_ camera: SIMD3<Float>, opacity: Float, tint: Float = 0) -> SIMD3<Float> {
    if opacity <= 0 && tint <= 0 { return camera }
    let grey = meshDot(camera, luma.xyz3) * luma.w
    if opacity >= 1 { return SIMD3(repeating: grey) }
    let veil = max(0, opacity)
    let base = camera + (SIMD3(repeating: grey) - camera) * veil
    // Cool only the neutral component. Keep saturated colours and black intact.
    let white = max(0, camera.min())
    let cool = SIMD3(-white, 0, min(white, max(0, 1 - camera.z)))
    return base + cool * (wash * tint * (1 - veil))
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

struct TintUniforms {
  let mask: UInt32
  let wash: Float
}
