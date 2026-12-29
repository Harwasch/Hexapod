import Capture
import Foundation

/// Sensor axes, before display rotation or crop. Pose columns are ARKit camera-to-world.
public struct ScanDepth: Sendable {
  public static let edgeFraction: Float = 0.02
  static let maximumDepth: Float = 8
  public let x, y, z, origin: SIMD3<Float>
  public let time: Double
  let focal, principal, imageSize: SIMD2<Float>
  let shutter: Double

  public init(x: SIMD3<Float>, y: SIMD3<Float>, z: SIMD3<Float>, origin: SIMD3<Float>,
    time: Double, focal: SIMD2<Float>, principal: SIMD2<Float>, imageSize: SIMD2<Float>, shutter: Double)
  {
    self.x = x
    self.y = y
    self.z = z
    self.origin = origin
    self.time = time
    self.focal = focal
    self.principal = principal
    self.imageSize = imageSize
    self.shutter = shutter > 0 && shutter.isFinite ? shutter : MotionBlurMeter.nominalShutterS
  }

  // Residual image motion at this depth, including cancellation when tracking a surface.
  func blur(_ point: SIMD3<Float>, uv: SIMD2<Float>, previous: Self?) -> Float {
    guard let previous, time > previous.time else { return .infinity }
    let offset = point - previous.origin
    let depth = -meshDot(offset, previous.z)
    guard depth > 0 else { return .infinity }
    let xy = SIMD2(meshDot(offset, previous.x), -meshDot(offset, previous.y))
    // MeshObservation uses the current sensor calibration for both poses.
    let delta = uv - (xy / depth * focal + principal)
    return sqrt(delta.x * delta.x + delta.y * delta.y) * Float(shutter / (time - previous.time))
  }

  /// One sample per 2×2 depth pixels (12,288 at 256×192). Central differences span
  /// four pixels to reduce noise. Don't infer a tangent across a foreground edge.
  /// Keep border observations for the denominator and legacy replay. Only
  /// samples inside the inset (the last argument) can earn a new clear.
  public func samples(width: Int, height: Int, previous: Self?,
    depth: (Int, Int) -> Float, confidence: (Int, Int) -> UInt8,
    visit: (SIMD3<Float>, SIMD3<Float>, Float, Bool) -> Void)
  {
    guard width > 4, height > 4 else { return }
    let size = SIMD2(Float(width), Float(height))
    let scale = imageSize / size
    let inset = size * Self.edgeFraction
    func uv(_ i: Int, _ j: Int) -> SIMD2<Float> {
      (SIMD2(Float(i), Float(j)) + 0.5) * scale
    }
    func offset(_ i: Int, _ j: Int, _ d: Float) -> SIMD3<Float> {
      let xy = (uv(i, j) - principal) / focal
      return (x * xy.x - y * xy.y - z) * d
    }
    for j in stride(from: 0, to: height, by: 2) {
      for i in stride(from: 0, to: width, by: 2) {
        let d = depth(i, j)
        guard d >= 0.1, d <= Self.maximumDepth, confidence(i, j) >= 1 else { continue }
        let centre = offset(i, j, d)
        let point = origin + centre
        func neighbour(_ u: Int, _ v: Int) -> SIMD3<Float>? {
          guard u >= 0, u < width, v >= 0, v < height else { return nil }
          let value = depth(u, v)
          guard abs(value - d) < d * 0.05, confidence(u, v) >= 1 else { return nil }
          return offset(u, v, value)
        }
        // Use a one-sided tangent at silhouettes and the sensor border. A
        // missing axis gives a zero normal, so isolated points cannot clear.
        let across = (neighbour(i + 2, j) ?? centre) - (neighbour(i - 2, j) ?? centre)
        let up = (neighbour(i, j - 2) ?? centre) - (neighbour(i, j + 2) ?? centre)
        let normal = meshCross(across, up)
        let pixel = SIMD2(Float(i), Float(j)) + 0.5
        let interior = (pixel - inset).min() >= 0 && (size - pixel - inset).min() >= 0
        visit(point, normal, blur(point, uv: pixel * scale, previous: previous), interior)
      }
    }
  }
}
