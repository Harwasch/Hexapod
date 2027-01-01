import Capture
import DroneKit
import DroneSimulated
import Foundation

@testable import DroneSupport

// Convert only sensor outputs. Never carry truth poses, synthetic bounds,
// simulated clear ranges or a simulated mesh into the phone registration.
private func capture(_ frames: [SpinScan.Keyframe], pictures: Bool) throws -> [SpinScan.Keyframe] {
  guard let first = frames.first else { return [] }
  var spin = SpinCapture(origin: first.depth.time)
  for frame in frames {
    let d = frame.depth
    let f = frame.picture
    let useDepth = !pictures && d.metres.contains(where: { (0.15...10).contains($0) })
    let p = d.camera.position
    let x = d.camera.rotateRay([1, 0, 0])
    let y = d.camera.rotateRay([0, 1, 0])
    let z = d.camera.rotateRay([0, 0, 1])
    let a = Double(f.width)
    let b = Double(f.height)
    let k = f.lens
    let input = CaptureFrame(
      index: spin.frames.count, timestamp: d.time - spin.origin,
      transform: [x.x, y.x, z.x, p.x, x.y, y.y, z.y, p.y, x.z, y.z, z.z, p.z, 0, 0, 0, 1],
      intrinsics: [k.fx * a, 0, k.cx * a, 0, k.fy * b, k.cy * b, 0, 0, 1],
      imageWidth: f.width, imageHeight: f.height, trackingState: "normal",
      depth: useDepth
        ? DepthReference(file: "d.f32", confidence: "c", width: d.width, height: d.height) : nil)
    try spin.append(
      input, luma: f.luma,
      depth: useDepth ? d.metres.withUnsafeBytes { Data($0) } : nil,
      mask: useDepth ? Data(d.metres.map { $0 > 0 ? 2 : 0 }) : nil, relativeError: 0.02)
  }
  return SpinPictures.measure(spin.frames)
}

func registeredSpin(_ scan: SpinScan, placement: SpinScan.Keyframe, pictures: Bool = false) throws
  -> SpinScan
{
  var frames = try capture(scan.keyframes + [placement], pictures: pictures)
  guard let reference = frames.popLast() else { throw CaptureError.incomplete }
  let profile = SimulatedWorld.profile
  let measured = SpinPictures.registered(
    frames, placement: reference, launch: scan.launch, profile: profile,
    calibration: reference.picture.width == 1920 ? .stress : nil)
  var result = SpinScan(vertices: [], triangles: [], keyframes: measured, launch: scan.launch)
  // Same surface builder as a phone with no AR mesh. Keep sparse returns
  // even when they cannot support an entire six-plane room boundary.
  if let mesh = try? SpinPictures.surface(measured) {
    result.vertices = mesh.vertices
    result.triangles = mesh.faces.flatMap { [$0.indices.x, $0.indices.y, $0.indices.z] }
  }
  result.placementDepth = reference.depth
  if reference.depth.pictureOnly {
    if SpinPictures.outline(reference.depth, launch: scan.launch, profile: profile) == nil {
      result.placementDepth?.metres = reference.depth.metres.map { _ in .nan }
    }
  }
  return result
}

extension Site {
  // A small horizontal exposure smear and read noise in 8-bit luma.
  // Only the renderer sees the physical camera. The adapter reads the
  // same perturbed transform for both kinds of phone.
  func phoneView(_ pose: Pose, time: Double) -> SpinScan.Keyframe {
    var frame = world.render(camera: pose, time: time, rgb: false)
    frame.depth = world.phoneDepth(camera: pose, time: time)
    var seed = world.seed ^ time.bitPattern
    let data = frame.picture.luma
    let w = frame.picture.width
    for i in data.indices where i % w > 0 && i % w < w - 1 {
      seed = seed &* 6_364_136_223_846_793_005 &+ 1
      let blurred = (Int(data[i - 1]) + 6 * Int(data[i]) + Int(data[i + 1]) + 4) / 8
      frame.picture.luma[i] = UInt8(clamping: blurred + Int((seed >> 32) % 7) - 3)
    }
    return frame
  }

  func walkExposure(_ pose: Pose, time: Double) -> SpinScan.Keyframe {
    if ProcessInfo.processInfo.environment["SORTIE_NATIVE_PHONE"] == "1" {
      return nativePhoneSensor(world, pose, time, image: true)
    }
    return phoneView(pose, time: time)
  }

  func padWalk() -> SpinScan {
    let pad = world.launch.position - P(0, SimulatedWorld.profile.halfExtents.y, 0)
    var result = SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
    var previous = pad
    func append(_ p: P, _ yaw: Double, _ pitch: Double) {
      result.keyframes.append(
        walkExposure(
          SimulatedWorld.pose(at: p, yaw: yaw, pitch: pitch),
          time: Double(result.keyframes.count) * 0.5))
    }
    for i in -12...12 {
      let angle = Double(i) * Double.pi / 24
      let spot = pad + 1.25 * P(sin(angle), 0, cos(angle))
      // Reject a physically blocked segment, never teleport through furniture.
      guard ScanPerson.walkable(world, from: previous, to: spot),
        ScanPerson.walkable(world, from: spot, to: pad)
      else { break }
      previous = spot
      let floor = world.groundHeight(x: spot.x)
      let p = P(spot.x, floor + 0.62, spot.z)
      append(p, -angle, -0.24)
      if i == 0 {
        append(p - P(0, 0.2, 0), 0, 0)
        append(p - P(0, 0.4, 0), 0, 0.28)
        append(p - P(0, 0.2, 0), 0, 0)
      }
    }
    // Approach for the final placement view. Include translation while
    // looking down, so a phone without depth gets two placement baselines.
    for i in 0...4 {
      let f = Double(i) / 4
      let p = (previous - pad) * (1 - f) + pad + P(0, 0.75, 0)
      append(
        p, previous.x >= pad.x ? -.pi / 2 : .pi / 2,
        -atan2(0.75, max(0.01, hypot(p.x - pad.x, p.z - pad.z))))
    }
    for dx in [-0.40, -0.20] {
      let target = pad + P(dx, 0, 0)
      guard ScanPerson.walkable(world, from: pad, to: target) else { continue }
      append(target + P(0, 0.75, 0), 0, -.pi / 2)
    }
    return result
  }

  func finishWalk(_ raw: SpinScan, pictures: Bool) throws -> SpinScan {
    let tap = SimulatedWorld.pose(
      at: world.launch.position + P(0, 0.75 - SimulatedWorld.profile.halfExtents.y, 0),
      yaw: 0, pitch: -.pi / 2)
    let t = (raw.keyframes.last?.picture.time ?? 0) + 0.5
    return try registeredSpin(raw, placement: walkExposure(tap, time: t), pictures: pictures)
  }

  func launchScan(
    mode: String = ProcessInfo.processInfo.environment["SORTIE_PHONE_SCAN"] ?? "legacy"
  ) throws -> SpinScan {
    if let prepared { return prepared }
    switch mode {
    case "legacy": return spin()
    case "measured", "pictures": return try finishWalk(padWalk(), pictures: mode == "pictures")
    default: throw DroneFailure.refused("Unknown phone scan")
    }
  }
}

// Assumed stress envelope for the native simulated sensor only.
extension SpinFit.Calibration {
  static var stress: Self { Self(scale: 0.02, focal: 0.01, range: 0.01) }
}
let nativeLens = Lens(fx: 1414.0 / 1920, fy: 1414.0 / 1440, cx: 0.5, cy: 0.5, calibrated: true)
func nativePhoneSensor(_ world: SimulatedWorld, _ pose: Pose, _ time: Double, image: Bool)
  -> SpinScan.Keyframe
{
  var d = world.depth(camera: pose, lens: nativeLens, width: 256, height: 192, time: time)
  var state = world.seed ^ (time.bitPattern &* 0x9e37_79b9_7f4a_7c15)
  func draw() -> Double {
    state = state &* 6_364_136_223_846_793_005 &+ 1
    return Double(state >> 32) / 4_294_967_296
  }
  d.camera = world.phonePose(pose, time: time)
  d.relativeError = 0.02
  d.positionBound = nil
  for i in d.metres.indices {
    let z = Double(d.metres[i])
    let x = ((Double(i % 256) + 0.5) / 256 - 0.5) / nativeLens.fx
    let y = ((Double(i / 256) + 0.5) / 192 - 0.5) / nativeLens.fy
    d.metres[i] =
      z * sqrt(1 + x * x + y * y) > 5 || z < 0.15 || draw() < 0.05
      ? .nan : Float(z * (1 + 0.012 * (2 * draw() - 1)))
  }
  var picture = CameraFrame(time: time, width: 1920, height: 1440, luma: [], lens: nativeLens)
  if image {
    picture =
      world.render(
        camera: pose, lens: nativeLens, width: 1920, height: 1440, time: time, rgb: false
      ).picture
    let data = picture.luma
    for i in data.indices where i % 1920 != 0 && i % 1920 != 1919 {
      let value = (Int(data[i - 1]) + 6 * Int(data[i]) + Int(data[i + 1]) + 4) / 8
      picture.luma[i] = UInt8(clamping: value + Int(7 * draw()) - 3)
    }
  }
  return .init(picture: picture, depth: d)
}
