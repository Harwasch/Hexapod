import CTracking
import DroneKit
import Foundation

extension Lens {
  func checked(_ w: Int, _ h: Int, count: Int) -> DTLens? {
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
  /// Read after begin, including a refused spin. Only assesses visual
  /// coverage at the measured pad with a level gimbal. FlightGuard must
  /// still observe a live stationary lock and prove take-off clearance.
  public enum StartCheck: String, Sendable {
    case invalid = "Check scan"
    case calibration = "Calibrate camera"
    case uncertainty = "Check scan accuracy"
    case texture = "Face nearby texture"
    case baseline = "Walk a wider arc"
    case agreement = "Rescan from another angle"
    case ready = "Ready"

    public var goodEnough: Bool { self == .ready }
    public var reason: String { rawValue }
  }
  public private(set) var startCheck = StartCheck.invalid

  /// Whether a wider baseline could supply missing launch-facing ranges.
  /// This never authorizes takeoff. Check startCheck and the live lock too.
  public enum SpinStep: String, Sendable {
    case left = "Step left"
    case right = "Step right"
    case relocate = "Move pad"
  }
  public private(set) var spinStep: SpinStep?
  private(set) var survey = DTSurvey()
  private var engine: Engine?
  private var bridge = HoverBridge()
  private var pending: DepthView?
  private var lastTime = -Double.infinity
  private var acquired = false
  private var lastAccepted: PoseEstimate?
  private var speedFixes = [(time: Double, position: SIMD3<Double>)]()
  private var calibrated = false
  private var boundedReadings = false
  private var launch = SIMD3<Double>.zero
  private var launchHeight: Double { launch.y }
  private var gimbalRange = 0.0...0.0

  public nonisolated let globeTie: GlobeTie?
  private var gps = GPSStream()
  private let motionNoise: MotionNoise?
  private var navigation = Navigation()
  private(set) var evidence = Navigation.Evidence.none
  var distantBearings: Int { navigation.distant }
  var fieldBearings: Int { navigation.bearings }
  private(set) var stereoPoints = 0
  private(set) var stereoInliers = 0
  private let cameraOffset: SIMD3<Double>

  /// Vector from airframe centre to optical centre, in metres, in the
  /// tilting camera frame (right, up, back). Zero preserves coincident
  /// centres for unmounted recordings. Use a measured offset for flight.
  public init(
    cameraOffset: SIMD3<Double> = .zero, globeTie: GlobeTie? = nil, motionNoise: MotionNoise? = nil
  ) {
    self.motionNoise = motionNoise
    self.cameraOffset = cameraOffset
    self.globeTie = globeTie
  }

  /// Submit each measurement once, in phone monotonic time. A fix needs
  /// an independently surveyed tie and an initial visual heading reference.
  public func observeGPS(_ fix: GPSMeasurement) {
    guard engine != nil, lastTime.isFinite, fix.time > lastTime, fix.time - lastTime <= 0.5 else {
      return
    }
    gps.observe(fix)
  }

  public func begin(scan: SpinScan, profile: DroneProfile) throws {
    startCheck = .invalid
    spinStep = nil
    survey = DTSurvey()
    engine = nil
    pending = nil
    bridge = HoverBridge()
    acquired = false
    lastAccepted = nil
    speedFixes.removeAll()
    gps = GPSStream()
    navigation = Navigation()
    lastTime = -.infinity
    calibrated = profile.lens.calibrated
    // Only the simulated receiver currently has a specified worst-case
    // delay, speed scale and heading walk. A physical profile still
    // needs these validated before motion may exclude a mirror.
    boundedReadings = profile.simulated
    guard (cameraOffset * cameraOffset).sum() <= 1, let pad = scan.launch.checked,
      !scan.keyframes.isEmpty, scan.keyframes.count <= 512
    else { throw DroneFailure.refused("Invalid spin scan") }
    launch = scan.launch.position
    gimbalRange = profile.gimbalRange
    let next = Engine()
    startCheck = .texture
    var usable = 0
    for key in scan.keyframes {
      let f = key.picture
      let d = key.depth
      guard let lens = f.lens.checked(f.width, f.height, count: f.luma.count),
        let depth = d.lens.checked(d.width, d.height, count: d.metres.count),
        let pose = d.camera.checked, abs(f.time - d.time) < 0.1,
        (0...0.1).contains(d.relativeError), (0...1).contains(d.positionBound ?? 0)
      else { continue }
      usable += Int(
        dt_add(
          next.handle, lens, f.luma, depth, d.metres, pose, d.relativeError,
          d.positionBound ?? .infinity, f.lens.calibrated ? f.time : .nan))
    }
    guard dt_finish_scan(next.handle) != 0 else {
      startCheck = .agreement
      throw DroneFailure.refused("Inconsistent spin depth and camera motion")
    }
    if calibrated, let lens = profile.lens.checked(480, 270, count: 480 * 270) {
      let arm = DTVec(x: cameraOffset.x, y: cameraOffset.y, z: cameraOffset.z)
      switch dt_prepare(next.handle, pad, arm, lens) {
      case 0: startCheck = .ready
      case 1: startCheck = .uncertainty
      case 2: startCheck = .texture
      case 3: startCheck = .baseline
      default: startCheck = .agreement
      }
    } else {
      startCheck = .calibration
    }
    survey = dt_survey(next.handle)
    if !startCheck.goodEnough {
      switch survey.step {
      case -1: spinStep = .left
      case 1: spinStep = .right
      case 2: spinStep = .relocate
      default: break
      }
    }
    guard usable > 0 || startCheck.goodEnough else {
      throw DroneFailure.refused("No usable spin landmarks")
    }
    engine = next
  }

  public func track(_ frame: CameraFrame, telemetry: Telemetry?) -> PoseEstimate {
    var estimate = locate(frame, telemetry: telemetry)
    estimate.place = prove(frame, beside: estimate)
    return estimate
  }

  // No bench test has proved the search on a real aircraft yet.
  private func prove(_ frame: CameraFrame, beside estimate: PoseEstimate) -> PlaceProof? {
    guard let engine, boundedReadings, calibrated, frame.lens.calibrated, frame.time == lastTime,
      let lens = frame.lens.checked(frame.width, frame.height, count: frame.luma.count)
    else { return nil }
    let place = dt_place(
      engine.handle, lens, frame.luma, frame.time,
      DTVec(x: cameraOffset.x, y: cameraOffset.y, z: cameraOffset.z))
    guard place.valid != 0, estimate.usableLock, estimate.source == .camera,
      estimate.time == frame.time, (0...3).contains(frame.time - place.time)
    else { return nil }
    let q = place.pose
    // The nose, or what points ahead of it when the camera looks straight
    // down or up.
    let nose = SIMD3(
      -2 * (q.x * q.z + q.w * q.y), -2 * (q.y * q.z - q.w * q.x), 2 * (q.x * q.x + q.y * q.y) - 1)
    let up = SIMD3(2 * (q.x * q.y - q.w * q.z), 0, 2 * (q.y * q.z + q.w * q.x))
    let ahead = abs(nose.y) < 0.9 ? nose : nose.y < 0 ? up : -up
    return PlaceProof(
      position: [q.p.x, q.p.y, q.p.z], yaw: atan2(ahead.x, -ahead.z),
      pitch: asin(max(-1, min(1, nose.y))), horizontalLimit: place.horizontal,
      verticalLimit: place.vertical, pictureTime: place.time, pictureID: place.id)
  }

  private func locate(_ frame: CameraFrame, telemetry: Telemetry?) -> PoseEstimate {
    evidence = .none
    stereoPoints = 0
    stereoInliers = 0
    let t = frame.time
    if let depth = pending, !(0...0.25).contains(t - depth.time) { pending = nil }
    let failure = PoseEstimate(time: t.isFinite ? t : 0, state: acquired ? .lost : .searching)
    guard let engine else { return failure }
    guard t.isFinite, t > lastTime,
      let lens = frame.lens.checked(frame.width, frame.height, count: frame.luma.count)
    else {
      pending = nil
      navigation = Navigation()
      bridge = HoverBridge()
      dt_reset(engine.handle)
      return failure
    }
    let fixTime = gps.pending?.time
    let gpsFix = gps.take(at: t, tie: globeTie)
    lastTime = t
    var calibratedNoise: MotionNoise?
    if let noise = motionNoise, globeTie != nil, calibrated, frame.lens.calibrated,
      let pitch = telemetry?.gimbalPitch, gimbalRange.contains(pitch),
      navigation.advance(telemetry, at: t, launch: launchHeight, noise: noise)
    {
      calibratedNoise = noise
    } else {
      navigation = Navigation()
    }
    var estimate = visual(
      frame, telemetry: telemetry, engine: engine, lens: lens, gpsFix: gpsFix, failure: failure)
    // Preserve the ordinary rejection and derivative resets in private.
    // A tentative registration can neither publish nor seed navigation.
    let confirming = dt_confirming(engine.handle) != 0
    if let weak = bridge.update(
      frame, telemetry, estimate,
      allowed: calibratedNoise == nil && calibrated && frame.lens.calibrated
        && gimbalRange.contains(telemetry?.gimbalPitch ?? .nan))
    {
      pending = nil
      dt_drop_bridge(engine.handle, t)
      return confirming ? failure : weak
    }
    if confirming { return failure }
    if let noise = calibratedNoise {
      let anchored = dt_stats(engine.handle).anchored != 0
      let seen =
        estimate.usableLock
        && navigation.observe(estimate, launch: launchHeight, fixed: anchored, noise: noise)
      if let gpsFix, let fixTime { navigation.fix(gpsFix, time: fixTime, noise: noise) }
      if !seen, let camera = navigation.camera(offset: cameraOffset), let pose = camera.checked {
        pending = nil
        var map = [Float](repeating: 0, count: 64 * 36)
        let field = dt_field(
          engine.handle, lens, frame.luma, t, pose, noise.scale, noise.speed, noise.yawWalk, &map,
          64, 36)
        guard field.valid >= 0, let coarse = navigation.coast(field, noise: noise) else {
          return failure
        }
        stereoPoints = Int(field.landmarks)
        stereoInliers = Int(field.inliers)
        estimate = navigation.resection(field, prior: coarse, offset: cameraOffset) ?? coarse
        if field.valid > 0, field.relative > 0, coarse.usableLock {
          pending = DepthView(
            time: t, width: 64, height: 36, metres: map, lens: frame.lens,
            camera: camera, relativeError: field.relative)
          pending?.texture = min(1, Double(field.matches) / 168)
        }
      }
    }
    if estimate.usableLock {
      evidence = estimate.source == .camera ? .camera : navigation.evidence
    }
    if pending?.time == t {
      pending?.positionBound = estimate.positionBound(age: max(0, t - estimate.time))
    }
    return estimate
  }

  private func visual(
    _ frame: CameraFrame, telemetry: Telemetry?, engine: Engine, lens: DTLens,
    gpsFix: SpinPosition?, failure: PoseEstimate
  ) -> PoseEstimate {
    let t = frame.time
    var prior = DTPrior(
      velocity: DTVec(x: .nan, y: .nan, z: .nan),
      offset: DTVec(x: cameraOffset.x, y: cameraOffset.y, z: cameraOffset.z), altitude: .nan,
      pitch: .nan, gimbal: .nan, yaw: .nan, hint: DTPose(), hasHint: 0,
      grounded: telemetry?.flight == .grounded ? 1 : 0,
      landing: telemetry?.flight == .landing ? 1 : 0, received: .nan, order: 0)
    if let hint = navigation.camera(offset: cameraOffset)?.checked {
      prior.hint = hint
      prior.hasHint = 1
    }
    if let info = telemetry, abs(info.receivedAt - t) <= 0.15 {
      prior.received = info.receivedAt
      if boundedReadings { prior.order = info.sourceOrder ?? 0 }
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
    let still = dt_still(engine.handle, t)
    speedFixes.removeAll { $0.time > still.suspect }
    let p = fit.pose
    var camera = Pose(position: [p.p.x, p.p.y, p.p.z], rotation: [p.x, p.y, p.z, p.w])
    guard fit.support > 0, camera.checked != nil, fit.error.isFinite else {
      pending = nil
      return failure
    }
    // Constant descent can look like scale change against an unanchored
    // floor. Require fixed spin support before claiming a landing pose.
    if telemetry?.flight == .landing && dt_stats(engine.handle).anchored == 0 {
      pending = nil
      return failure
    }
    let b = fit.body
    var body = Pose(position: [b.p.x, b.p.y, b.p.z], rotation: [b.x, b.y, b.z, b.w])
    // A shallow view of one facade can exchange pitch for height even
    // with dozens of inliers. Check the independent surveyed pad before
    // accepting a stationary solution or propagating any of its landmarks.
    if let info = telemetry, info.flight == .grounded {
      let delta = body.position - launch
      guard info.motorsOn == false, abs(t - info.receivedAt) <= 0.15,
        abs(info.height ?? .infinity) <= 0.1, let speed = info.velocity,
        (speed * speed).sum() <= 0.01, (delta * delta).sum() <= 0.0025
      else {
        pending = nil
        navigation = Navigation()
        bridge = HoverBridge()
        dt_reset(engine.handle)
        return failure
      }
    }
    // Preserve the last physically possible position across resets. After
    // a blackout, even a geometrically excellent match cannot move the
    // aircraft farther than the intervening time permits.
    if let old = lastAccepted, let origin = old.body {
      let delta = body.position - origin.position
      let reachable = 2 * (t - old.time) + min(0.15, fit.error + old.error) + 0.05
      if (delta * delta).sum() > reachable * reachable {
        pending = nil
        navigation = Navigation()
        bridge = HoverBridge()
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
    result.turnLimit = fit.turn
    // Fuse only after the independent visual lock gate. This correction
    // cannot seed recognition, populate the landmark map or raise confidence.
    if result.usableLock, telemetry?.flight != .grounded, let gpsFix {
      let d = gpsFix.correction(from: body.position, error: fit.error)
      body.position += d
      camera.position += d
      result.body = body
      result.camera = camera
      result.error = sqrt(fit.error * fit.error + (d * d).sum())
    }
    // Arrival time is known, exposure time is not. Propagate a bounded
    // ±80 ms residual delay as a uniform random variable. Neighbouring
    // features share this error even when reprojection RMS is tiny.
    if let velocity {
      result.velocityError = 0.05
      if let info = telemetry, let v = info.velocity,
        (0...0.15).contains(t - info.receivedAt), (v * v).sum() <= 9
      {
        let q = body.rotation
        let u = SIMD3(q.x, q.y, q.z)
        func cross(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> SIMD3<Double> {
          SIMD3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x)
        }
        let measured = v + cross(u, v * q.w + cross(u, v)) * 2
        let delta = measured - velocity
        let residual = sqrt((delta * delta).sum())
        if residual < 0.5 {
          let sigma = motionNoise?.speed ?? 0.08
          let gain = 0.01 / (0.01 + sigma * sigma)
          result.velocity = velocity + delta * gain
          result.velocityError = hypot(max(0.05, sigma), residual * (1 - gain))
        } else {
          result.velocityError = residual
        }
      }
    }
    // Use the second moment of the actual fused velocity. A short
    // exposure interval can make the raw inter-frame estimate too slow.
    if let fused = result.velocity {
      let rmsSpeed = hypot(sqrt((fused * fused).sum()), result.velocityError)
      result.error = hypot(result.error, rmsSpeed * 0.08 / sqrt(3))
    }
    // Compare complete capture errors after timing compensation. Adding
    // timing again to the inherited term on every picture would charge
    // the same jitter hundreds of times. A local fit cannot reduce it.
    result.error = max(result.error, dt_floor(engine.handle))
    // The same view again measures nothing new. Charge what the drone can
    // have done behind it, and never let waiting lower the last limit.
    result.error = hypot(result.error, still.hidden / 3)
    if still.speed > 0, let old = lastAccepted { result.error = max(result.error, old.error) }
    // An older search contributes a full limit after timing and floor charges.
    result.error += dt_transfer(engine.handle) / 3
    result.confidence = min(result.confidence, 0.05 / result.error)
    if result.confidence <= 0.5 { result.state = .weak }
    dt_commit(engine.handle, t, result.error, result.usableLock ? 1 : 0)
    if dt_confirming(engine.handle) != 0 {
      pending = nil
      return result
    }
    if !result.usableLock {
      pending = nil
      result.state = .weak
      result.turnLimit = .infinity
    } else if fit.relative > 0 {
      pending = DepthView(
        time: t, width: w, height: h, metres: map, lens: frame.lens, camera: camera,
        relativeError: fit.relative)
      pending?.texture = fit.texture
      pending?.turnLimit = fit.turn.isFinite ? fit.turn : nil
    }
    if result.usableLock {
      // A weak or tentative pose cannot end a gap. Use the two optical
      // body centres, before any common-world GPS correction.
      let position = SIMD3(b.p.x, b.p.y, b.p.z)
      // Each chord encloses the same endpoint. Use the tightest,
      // never average correlated measurements. An earlier exposure
      // helps when timing uncertainty exceeds a single frame period.
      if !speedFixes.isEmpty {
        let reported = result.velocity ?? .zero
        var radius = Double.infinity
        for old in speedFixes {
          let r = motionRadius(
            t - old.time, position - old.position, reported, simulated: boundedReadings)
          radius = min(radius, r)
        }
        result.velocityError = max(result.velocityError, radius / 3)
      }
      result.velocityError = max(result.velocityError, still.speed / 3)
      if still.speed == 0 {
        if speedFixes.count == 8 { speedFixes.removeFirst() }
        speedFixes.append((t, position))
      }
    }
    acquired = true
    lastAccepted = result
    return result
  }

  // Read only after the timed call. These counters let replay tests
  // distinguish registrations from propagation through the local map.
  var mapStats: DTMapStats? { engine.map { dt_stats($0.handle) } }

  /// Score a proposed optical pose, in spin coordinates, at the 480x270
  /// tracking resolution. A prediction cannot grant a lock or motion.
  public func forecast(camera: Pose, lens: Lens) -> TrackingForecast {
    guard let engine, calibrated, lens.calibrated, let pose = camera.checked,
      let k = lens.checked(480, 270, count: 480 * 270)
    else {
      return TrackingForecast(landmarks: [], regions: 0, spinVisible: false, likelyToHold: false)
    }
    var points = [DTLandmark](repeating: DTLandmark(), count: 576)
    var regions: Int32 = 0
    var anchors: Int32 = 0
    let n = Int(dt_forecast(engine.handle, pose, k, &points, 576, &regions, &anchors))
    let landmarks = points.prefix(n).map { m in
      TrackingLandmark(
        position: [m.point.x, m.point.y, m.point.z],
        viewpoint: [m.origin.x, m.origin.y, m.origin.z], viewRange: m.minimum...m.maximum,
        quality: m.quality, poseError: m.sigma, fixed: m.fixed != 0)
    }
    return TrackingForecast(
      landmarks: landmarks, regions: Int(regions),
      spinVisible: anchors >= 5 && landmarks.filter { $0.fixed }.count >= 24,
      likelyToHold: n >= 36 && regions >= 6)
  }

  /// Evaluate up to 32 proposed optical poses, starting at the last camera
  /// measurement. Return nil for an invalid path or an unavailable lock.
  /// The bound assumes continued tracking. It never proves clearance.
  public func forecast(path: [Pose], lens: Lens) -> [PathForecast]? {
    guard let engine, path.count <= 32, calibrated, lens.calibrated,
      lens.checked(480, 270, count: 480 * 270) != nil,
      evidence == .camera, let current = lastAccepted, current.usableLock, current.time == lastTime,
      var previous = current.camera?.position
    else { return nil }
    var result = [PathForecast]()
    var distance = 0.0
    let base = current.positionBound(age: 0)
    for pose in path {
      guard pose.checked != nil else { return nil }
      let view = forecast(camera: pose, lens: lens)
      let d = pose.position - previous
      distance += sqrt((d * d).sum())
      previous = pose.position
      let bound = dt_projected_bound(engine.handle, base, distance)
      result.append(
        PathForecast(
          distance: distance, positionBound: bound,
          spinVisible: view.spinVisible, likelyToHold: view.likelyToHold && bound <= 0.3))
    }
    return result
  }

  public func takeDepth() -> DepthView? {
    defer { pending = nil }
    return pending
  }
}

// v(h) - mean(v) = integral(t * a(t), 0...h) / h. Opposite constant
// accelerations attain both endpoints with the same displacement and
// midpoint packet. Assume |a| <= 3.2 m/s². The actual fusion offset
// includes smoothing, so charge it once, even on a fresh short chord.
func endpointRadius(interval: Double, centreOffset: Double) -> Double {
  3.2 * interval / 2 + centreOffset
}

func motionRadius(
  _ dt: Double, _ displacement: SIMD3<Double>, _ reported: SIMD3<Double>, simulated: Bool
) -> Double {
  func radius(_ h: Double) -> Double {
    let d = displacement / h - reported
    return endpointRadius(interval: h, centreOffset: sqrt((d * d).sum()))
  }
  // As for the tracker reachability check, assume total speed <= 2 m/s.
  // This also covers a reset with no derivative (guard uses zero).
  let full = 2 + sqrt((reported * reported).sum())
  // Simulated 10 Hz exposures, radio 25...55 ms. Arrival differences
  // in adjacent cadence bins cannot overlap.
  let cadence = (10 * dt).rounded() / 10
  if simulated, cadence > 0, abs(dt - cadence) <= 0.030000001 {
    return min(full, radius(cadence))
  }
  // Assume 0...85 ms exposure-to-receipt on hardware (must be bench
  // verified). The bound is convex in reciprocal duration, so check
  // both extremes. Never round hardware arrivals to simulator ticks.
  let jitter = simulated ? 0.03 : 0.085
  guard dt > jitter else { return full }
  return min(full, max(radius(dt - jitter), radius(dt + jitter)))
}
