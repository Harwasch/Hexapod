import Capture
import DroneKit
import DroneSimulated
import Foundation

@testable import DroneSupport

// Give SpinCapture only recorder-sized luma, depth, confidence and reported
// transforms. Never carry over the simulator's bound or its synthetic clear ranges.
private func capture(_ frame: SpinScan.Keyframe) throws -> SpinScan.Keyframe? {
  let d = frame.depth
  let f = frame.picture
  let w = d.width
  let h = d.height
  guard d.metres.contains(where: { (0.15...10).contains($0) }) else { return nil }
  var luma = [UInt8](repeating: 0, count: w * h)
  for i in luma.indices {
    let x = (2 * (i % w) + 1) * f.width / (2 * w)
    let y = (2 * (i / w) + 1) * f.height / (2 * h)
    luma[i] = f.luma[y * f.width + x]
  }
  let p = d.camera.position
  let x = d.camera.rotateRay([1, 0, 0])
  let y = d.camera.rotateRay([0, 1, 0])
  let z = d.camera.rotateRay([0, 0, 1])
  let a = Double(w)
  let b = Double(h)
  let k = d.lens
  let input = CaptureFrame(
    index: 0, timestamp: 0,
    transform: [x.x, y.x, z.x, p.x, x.y, y.y, z.y, p.y, x.z, y.z, z.z, p.z, 0, 0, 0, 1],
    intrinsics: [k.fx * a, 0, k.cx * a, 0, k.fy * b, k.cy * b, 0, 0, 1],
    imageWidth: w, imageHeight: h, trackingState: "normal",
    depth: DepthReference(file: "d.f32", confidence: "c", width: w, height: h))
  var spin = SpinCapture(origin: d.time)
  try spin.append(
    input, luma: luma, depth: d.metres.withUnsafeBytes { Data($0) },
    mask: Data(d.metres.map { $0 > 0 ? 2 : 0 }), relativeError: 0.02)
  return spin.frames.first
}

// No simulator, truth poses, error schedule or map are available here.
func registeredSpin(_ scan: SpinScan, placement: SpinScan.Keyframe) throws -> SpinScan {
  let reference = try capture(placement)
  let registration = reference.map(SpinRegistration.init)
  var result = scan
  result.keyframes = try scan.keyframes.compactMap { frame in
    guard var key = try capture(frame) else { return nil }
    key.depth.positionBound = registration?.bound(for: key)
    return key
  }
  return result
}

extension Site {
  func launchScan(
    mode: String = ProcessInfo.processInfo.environment["SORTIE_PHONE_SCAN"] ?? "legacy"
  ) throws -> SpinScan {
    switch mode {
    case "legacy": return spin()
    case "measured": break
    default: throw DroneFailure.refused("Unknown phone scan")
    }
    let scan = spin(includeWalking: false)

    // One extra placement observation, vertically above the surveyed pad.
    let time = (scan.keyframes.last?.depth.time ?? 0) + 0.5
    let camera = SimulatedWorld.pose(
      at: world.launch.position + World(0, 2.05 - SimulatedWorld.profile.halfExtents.y, 0),
      yaw: 0, pitch: -.pi / 2)
    var tap = world.render(camera: camera, time: time, rgb: false)
    tap.depth = world.phoneDepth(camera: camera, time: time)
    return try registeredSpin(scan, placement: tap)
  }
}
