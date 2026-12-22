import Capture
import Foundation
import LiveSplat

/// Columns of an ARKit rigid transform. Translation applies only to positions.
struct MeshPose: Sendable, Codable, Equatable {
  var x = SIMD3<Float>(1, 0, 0)
  var y = SIMD3<Float>(0, 1, 0)
  var z = SIMD3<Float>(0, 0, 1)
  var origin = SIMD3<Float>.zero

  func rotate(_ v: SIMD3<Float>) -> SIMD3<Float> {
    x * v.x + y * v.y + z * v.z
  }

  func position(_ v: SIMD3<Float>) -> SIMD3<Float> { origin + rotate(v) }

  func local(_ point: SIMD3<Float>) -> SIMD3<Float> {
    let d = point - origin
    func dot(_ axis: SIMD3<Float>) -> Float {
      d.x * axis.x + d.y * axis.y + d.z * axis.z
    }
    return SIMD3(dot(x), dot(y), dot(z))
  }
}

struct MeshCameraSample: Sendable {
  let pose: MeshPose
  let time: Double
}

/// Both depth and intrinsics use the landscape sensor axes, independent of the display.
struct MeshObservation {
  let camera: MeshCameraSample
  let previous: MeshCameraSample?
  let focal: SIMD2<Float>
  let principal: SIMD2<Float>
  let imageSize: SIMD2<Float>
  let depthSize: SIMD2<Float>
  let shutter: Double

  /// Suppress crawling guidance until motion shifts the projected centre or a corner
  /// by at least a sensor pixel at one metre.
  var motionVisible: Bool {
    guard let previous, previous.time < camera.time else { return false }
    for offset: SIMD3<Float> in [[0, 0, -1], [0.5, 0.5, -1]] {
      let before = previous.pose.local(camera.pose.position(offset))
      guard before.z < 0 else { return true }
      let delta = project(before) - project(offset)
      if delta.x * delta.x + delta.y * delta.y >= 1 { return true }
    }
    return false
  }

  private func project(_ p: SIMD3<Float>) -> SIMD2<Float> {
    SIMD2(p.x, -p.y) / -p.z * focal + principal
  }

  // Estimate smear for this particular surface. Turning to track it can cancel
  // translation. The capture cue deliberately adds both magnitudes instead.
  private func blurPixels(_ point: SIMD3<Float>, uv: SIMD2<Float>) -> Float {
    guard let previous, camera.time > previous.time else { return .infinity }
    let p = previous.pose.local(point)
    guard p.z < 0 else { return .infinity }
    let delta = uv - project(p)
    let exposure = shutter.isFinite && shutter > 0 ? shutter : MotionBlurMeter.nominalShutterS
    return sqrt(delta.x * delta.x + delta.y * delta.y)
      * Float(exposure / (camera.time - previous.time))
  }

  func visiblePixel(_ point: SIMD3<Float>, voxel: Float,
    depth: (Int, Int) -> Float) -> SIMD2<Float>?
  {
    let p = camera.pose.local(point)
    guard p.z < 0 else { return nil }
    let uv = project(p)
    let pixel = uv * depthSize / imageSize
    guard pixel.x >= 0, pixel.y >= 0, pixel.x < depthSize.x, pixel.y < depthSize.y else { return nil }
    let measured = depth(Int(pixel.x), Int(pixel.y))
    return measured > 0 && abs(measured + p.z) <= voxel * 2 ? uv : nil
  }

  func observe(
    point: SIMD3<Float>, normal: SIMD3<Float>, coverage: inout MeshCoverage, anchor: UUID? = nil,
    depth: (Int, Int) -> Float
  ) -> (visible: Bool, opacity: Float, hint: MeshHint) {
    let uv = visiblePixel(point, voxel: coverage.rule.voxel, depth: depth)
    if coverage.rule.stillDetail != nil {
      return (uv != nil, coverage.opacity(at: point), .none)
    }
    guard let uv else {
      return (false, coverage.opacity(at: point), coverage.hint(at: point, camera: camera.pose.origin))
    }
    // Depth establishes which side is visible. Winding must not turn a
    // front-on hit into a grazing rejection when an anchor is rebuilt.
    let ray = camera.pose.origin - point
    let facing = normal.x * ray.x + normal.y * ray.y + normal.z * ray.z
    let axis = facing < 0 ? -normal : normal
    let blur = blurPixels(point, uv: uv)
    let opacity = coverage.observe(
      point: point, normal: axis,
      camera: camera.pose.origin, time: camera.time,
      blurPixels: blur, anchor: anchor)
    let hint = coverage.hint(at: point, camera: camera.pose.origin, visibleNormal: axis, blurPixels: blur)
    return (true, opacity, hint)
  }
}
