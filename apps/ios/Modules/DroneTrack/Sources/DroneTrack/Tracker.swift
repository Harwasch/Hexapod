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
  private var pending: DepthView?
  private var lastTime = -Double.infinity
  private var acquired = false
  private var lastAccepted: PoseEstimate?
  private var calibrated = false
  private var launchHeight = 0.0
  private var gimbalRange = 0.0...0.0

  public nonisolated let globeTie: GlobeTie?
  private var gps = GPSStream()
  private let cameraOffset: SIMD3<Double>

  /// Vector from airframe centre to optical centre, in metres, in the
  /// tilting camera frame (right, up, back). Zero preserves coincident
  /// centres for unmounted recordings. Use a measured offset for flight.
  public init(cameraOffset: SIMD3<Double> = .zero, globeTie: GlobeTie? = nil) {
    self.cameraOffset = cameraOffset
    self.globeTie = globeTie
  }

  /// Submit each measurement once, in phone monotonic time. A fix needs
  /// an independently surveyed tie and a concurrent visual lock.
  public func observeGPS(_ fix: GPSMeasurement) {
    guard engine != nil, lastTime.isFinite, fix.time > lastTime, fix.time - lastTime <= 0.5 else {
      return
    }
    gps.observe(fix)
  }

  public func begin(scan: SpinScan, profile: DroneProfile) throws {
    engine = nil
    pending = nil
    acquired = false
    lastAccepted = nil
    gps = GPSStream()
    lastTime = -.infinity
    calibrated = profile.lens.calibrated
    guard (cameraOffset * cameraOffset).sum() <= 1, scan.launch.checked != nil,
      !scan.keyframes.isEmpty, scan.keyframes.count <= 512
    else { throw DroneFailure.refused("Invalid spin scan") }
    launchHeight = scan.launch.position.y
    gimbalRange = profile.gimbalRange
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
    if let depth = pending, !(0...0.25).contains(t - depth.time) { pending = nil }
    let failure = PoseEstimate(time: t.isFinite ? t : 0, state: acquired ? .lost : .searching)
    guard let engine else { return failure }
    guard t.isFinite, t > lastTime,
      let lens = frame.lens.checked(frame.width, frame.height, count: frame.luma.count)
    else {
      pending = nil
      dt_reset(engine.handle)
      return failure
    }
    let gpsFix = gps.take(at: t, tie: globeTie)
    lastTime = t
    var prior = DTPrior(
      velocity: DTVec(x: .nan, y: .nan, z: .nan),
      offset: DTVec(x: cameraOffset.x, y: cameraOffset.y, z: cameraOffset.z), altitude: .nan,
      pitch: .nan, gimbal: .nan, yaw: .nan)
    if let info = telemetry, abs(info.receivedAt - t) <= 0.15 {
      if let v = info.velocity, (v * v).sum() <= 9 {
        prior.velocity = DTVec(x: v.x, y: v.y, z: v.z)
      }
      if let height = info.height, abs(height) < 100 { prior.altitude = height + launchHeight }
      if let angle = info.gimbalPitch, abs(angle) <= Double.pi / 2, gimbalRange.contains(angle) {
        prior.gimbal = angle
      }
      if let yaw = info.attitude?.y, abs(yaw) < 1e5 { prior.yaw = yaw }
      if let pitch = info.attitude?.x, abs(pitch) < 0.6 { prior.pitch = pitch }
    }
    let w = 64
    let h = 36
    var map = [Float](repeating: 0, count: w * h)
    let fit = dt_track(engine.handle, lens, frame.luma, t, prior, &map, Int32(w), Int32(h))
    let p = fit.pose
    var camera = Pose(position: [p.p.x, p.p.y, p.p.z], rotation: [p.x, p.y, p.z, p.w])
    guard fit.support > 0, camera.checked != nil, fit.error.isFinite else {
      pending = nil
      return failure
    }
    let b = fit.body
    var body = Pose(position: [b.p.x, b.p.y, b.p.z], rotation: [b.x, b.y, b.z, b.w])
    // Preserve the last physically possible position across resets. After
    // a blackout, even a geometrically excellent match cannot move the
    // aircraft farther than the intervening time permits.
    if let old = lastAccepted, let origin = old.body {
      let delta = body.position - origin.position
      let reachable = 2 * (t - old.time) + min(0.15, fit.error + old.error) + 0.05
      if (delta * delta).sum() > reachable * reachable {
        pending = nil
        dt_reset(engine.handle)
        return failure
      }
    }
    let v = fit.velocity
    let velocity: SIMD3<Double>? = fit.hasVelocity == 0 ? nil : [v.x, v.y, v.z]
    let confidence = calibrated && frame.lens.calibrated ? fit.confidence : 0
    var result = PoseEstimate(
      time: t, state: confidence > 0.5 ? .locked : .weak, body: body, camera: camera,
      velocity: velocity, error: fit.error, confidence: confidence)
    // Fuse only after the independent visual lock gate. This correction
    // cannot seed recognition, populate the landmark map or raise confidence.
    if result.usableLock, let gpsFix {
      let d = gpsFix.correction(from: body.position, error: fit.error)
      body.position += d
      camera.position += d
      result.body = body
      result.camera = camera
      result.error = sqrt(fit.error * fit.error + (d * d).sum())
    }
    if !result.usableLock {
      pending = nil
      result.state = .weak
    } else if fit.relative > 0 {
      pending = DepthView(
        time: t, width: w, height: h, metres: map, lens: frame.lens, camera: camera,
        relativeError: fit.relative)
      pending?.texture = fit.texture
    }
    acquired = true
    lastAccepted = result
    return result
  }

  // Read only after the timed call. These counters let replay tests
  // distinguish registrations from propagation through the local map.
  var mapStats: DTMapStats? { engine.map { dt_stats($0.handle) } }

  public func takeDepth() -> DepthView? {
    defer { pending = nil }
    return pending
  }
}
