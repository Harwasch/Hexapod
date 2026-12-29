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

  func accumulate(into coverage: inout ScanCoverage, depth: (Int, Int) -> Float,
    confidence: (Int, Int) -> UInt8)
  {
    func view(_ sample: MeshCameraSample) -> ScanDepth {
      let pose = sample.pose
      return ScanDepth(x: pose.x, y: pose.y, z: pose.z, origin: pose.origin, time: sample.time,
        focal: focal, principal: principal, imageSize: imageSize, shutter: shutter)
    }
    let current = view(camera)
    current.samples(width: Int(depthSize.x), height: Int(depthSize.y), previous: previous.map(view),
      depth: depth, confidence: confidence) { point, normal, blur, interior in
        coverage.observe(point: point, normal: normal, camera: current.origin,
          time: current.time, blurPixels: blur, interior: interior)
      }
  }

  private func project(_ p: SIMD3<Float>) -> SIMD2<Float> {
    SIMD2(p.x, -p.y) / -p.z * focal + principal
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
}
