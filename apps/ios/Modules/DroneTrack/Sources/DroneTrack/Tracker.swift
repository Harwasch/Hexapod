import CTracking
import DroneKit
import Foundation

extension Lens {
  fileprivate func checked(_ w: Int, _ h: Int, count: Int) -> DTLens? {
    guard (16...4096).contains(w), (16...4096).contains(h), count == w * h,
      (0.1...8).contains(fx), (0.1...8).contains(fy),
      (0...1).contains(cx), (0...1).contains(cy)
    else { return nil }
    return DTLens(width: Int32(w), height: Int32(h), fx: fx, fy: fy, cx: cx, cy: cy)
  }
}

extension Pose {
  fileprivate var checked: DTPose? {
    let q = rotation
    guard (position * position).sum() < 1e8, abs((q * q).sum() - 1) < 0.001 else { return nil }
    return DTPose(
      p: DTVec(x: position.x, y: position.y, z: position.z), x: q.x, y: q.y, z: q.z, w: q.w)
  }
}

// Owned exclusively by the actor. Never expose a borrowed buffer past its call.
private final class Engine {
  let handle = dt_create()!
  deinit { dt_free(handle) }
}

public actor DroneTracker: DroneTracking {
  private var engine: Engine?
  private var lastTime = -Double.infinity
  private var acquired = false
  private var calibrated = false

  public init() {}

  public func begin(scan: SpinScan, profile: DroneProfile) throws {
    engine = nil
    acquired = false
    lastTime = -.infinity
    calibrated = profile.lens.calibrated
    guard scan.launch.checked != nil, !scan.keyframes.isEmpty, scan.keyframes.count <= 512
    else { throw DroneFailure.refused("Invalid spin scan") }
    let next = Engine()
    var usable = 0
    for key in scan.keyframes {
      let f = key.picture
      let d = key.depth
      guard let lens = f.lens.checked(f.width, f.height, count: f.luma.count),
        let depth = d.lens.checked(d.width, d.height, count: d.metres.count),
        let pose = d.camera.checked, abs(f.time - d.time) < 0.1,
        (0...0.1).contains(d.relativeError)
      else { continue }
      usable += Int(dt_add(next.handle, lens, f.luma, depth, d.metres, pose, d.relativeError))
    }
    guard usable > 0 else { throw DroneFailure.refused("No usable spin landmarks") }
    engine = next
  }

  public func track(_ frame: CameraFrame, telemetry: Telemetry?) -> PoseEstimate {
    let t = frame.time
    let failure = PoseEstimate(time: t.isFinite ? t : 0, state: acquired ? .lost : .searching)
    guard let engine else { return failure }
    guard t.isFinite, t > lastTime,
      let lens = frame.lens.checked(frame.width, frame.height, count: frame.luma.count)
    else {
      dt_reset(engine.handle)
      return failure
    }
    lastTime = t
    let fit = dt_track(engine.handle, lens, frame.luma, t)
    let p = fit.pose
    let camera = Pose(position: [p.p.x, p.p.y, p.p.z], rotation: [p.x, p.y, p.z, p.w])
    guard fit.support > 0, camera.checked != nil, fit.error.isFinite else { return failure }
    let confidence = calibrated && frame.lens.calibrated ? fit.confidence : 0
    acquired = true
    return PoseEstimate(
      time: t, state: confidence > 0.5 ? .locked : .weak, body: camera, camera: camera,
      error: fit.error, confidence: confidence)
  }

  public func takeDepth() -> DepthView? { nil }
}
