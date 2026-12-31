import DroneKit
import DroneSimulated
import Foundation

/// Direct camera control for paired diagnostics. DroneTrack sees only the
/// handheld scan, delayed decoded luma and telemetry, never simulated truth.
final class CameraControl: SimTracking {
  let tracker: any DroneTracking
  var pictures = 0, visual = 0, coarse = 0
  var latest = PoseEstimate(time: 0, state: .searching)
  var depth: DepthView?
  var stamp = -Double.infinity
  var exposure: Exposure?
  var history = [Telemetry]()
  var telemetry: Telemetry? { history.last { $0.receivedAt <= stamp } }

  func remember(_ t: Telemetry) {
    guard t.receivedAt > (history.last?.receivedAt ?? -.infinity) else { return }
    history.append(t)
    if history.count > 16 { history.removeFirst() }
  }
  var noise: NoiseModel

  init(_ tracker: any DroneTracking, seed: UInt64) {
    self.tracker = tracker
    noise = NoiseModel(seed: seed)
  }
  func estimate(_ state: SimulationState) -> PoseEstimate { latest }

  static func scan(_ world: SimulatedWorld, recordedPad: Pose? = nil) -> SpinScan {
    var scan = world.spinScan(rgb: false, extended: true)
    if let recordedPad { scan.launch = recordedPad }
    // Lower the phone to the launch pad. Limit measured LiDAR range
    // even if there is a distant textured wall.
    for step in 0...5 {
      let p = scan.launch.position + P(0.008, 1.205 - 0.24 * Double(step), 0.008)
      let pose = SimulatedWorld.pose(at: p, yaw: 0)
      let t = Double(scan.keyframes.count) * 0.5
      var key = world.render(camera: pose, time: t, rgb: false)
      var d = world.depth(camera: pose, width: 96, height: 54, time: t)
      let lens = d.lens
      for i in d.metres.indices {
        let u = ((Double(i % 96) + 0.5) / 96 - lens.cx) / lens.fx
        let v = ((Double(i / 96) + 0.5) / 54 - lens.cy) / lens.fy
        if Double(d.metres[i]) * sqrt(1 + u * u + v * v) > 5 { d.metres[i] = 0 }
      }
      d.relativeError = 0.008
      d.positionBound = 0
      key.depth = d
      scan.keyframes.append(key)
    }
    return scan
  }

  func frame(_ state: SimulationState) -> CameraFrame? {
    guard let video = state.video, video.time > stamp else { return nil }
    stamp = video.time
    exposure = video
    var frame = video.picture(rgb: false).picture
    for i in frame.luma.indices {
      frame.luma[i] = UInt8(clamping: Int(frame.luma[i]) + Int((noise.random() + 1) * 4) - 4)
    }
    pictures += 1
    return frame
  }

  func receive(_ estimate: PoseEstimate) {
    latest = estimate
    if estimate.usableLock {
      if estimate.source == .camera { visual += 1 } else { coarse += 1 }
    }
  }
}

extension PoseEstimate {
  // Keep the runner usable with both tracker revisions. Match C's
  // preciseCameraLock without taking a runtime dependency on DroneTrack.
  func canCapture(at now: Double) -> Bool {
    source == .camera && camera != nil && positionBound(age: now - time) < 0.30
  }
}
