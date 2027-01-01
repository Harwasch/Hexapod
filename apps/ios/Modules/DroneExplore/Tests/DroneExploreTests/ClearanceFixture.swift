import DroneKit
import DroneSimulated

/// A positive control for tests of downstream consumers. Four continuous
/// range images look across an empty shaft at a plane beyond the pad.
/// Add the original sweep afterwards so its hits still veto travel.
/// Never use these synthetic views to score an opening scan.
extension SpinScan {
  func withClearShaft() -> SpinScan {
    let w = 120, h = 96
    let lens = Lens(fx: 0.40, fy: 0.50, cx: 0.5, cy: 0.5, calibrated: true)
    var result = self
    for x in [-0.60, -0.20, 0.20, 0.60] {
      let pose = SimulatedWorld.pose(at: launch.position + SIMD3<Double>(x, 1.08, 3.52 + x), yaw: 0)
      var depth = DepthView(
        time: x + 1, width: w, height: h, metres: .init(repeating: 6.4, count: w * h),
        lens: lens, camera: pose, relativeError: 0.01)
      depth.positionBound = 0.02
      let picture = CameraFrame(
        time: depth.time, width: w, height: h, luma: .init(repeating: 128, count: w * h), lens: lens)
      result.keyframes.insert(.init(picture: picture, depth: depth), at: 0)
    }
    return result
  }
}
