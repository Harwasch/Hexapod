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
  private var calibrated = false
  private var launch = SIMD3<Double>.zero
  private var launchHeight: Double { launch.y }
  private var gimbalRange = 0.0...0.0

  public nonisolated let globeTie: GlobeTie?
  private var gps = GPSStream()
  private var receiver = ReceiverRadius()
  private let motionNoise: MotionNoise?
  private var navigation = Navigation()
  // Replay-only decomposition, in metres at one sigma.
  private(set) var positionTerms = (visual: 0.0, exposure: 0.0, clock: 0.0, floor: 0.0)
  private var speedCheck = SpeedCheck()
  private var visualSpeed = VisualSpeed()
  private var readings = VelocityGate()
  private var association: PoseEstimate?
  private var speedEnvelope = 3.5
  private var clock = ExposureClock()
  private var packetTime = -Double.infinity
  private var sourceOrder: UInt64?
  /// Seconds by which simultaneous receipts sample speed later than
  /// the picture. Includes jitter in the next sample, not absolute latency.
  public var speedTiming: (offset: Double, sigma: Double) { (clock.offset, clock.sigma) }
  private(set) var evidence = Navigation.Evidence.none
  var distantBearings: Int { navigation.distant }
  var fieldBearings: Int { navigation.bearings }
  private(set) var stereoPoints = 0
  private(set) var stereoInliers = 0
  /// Maximum usable exposure radius in metres. Default to the 1 m
  /// survey target. A tighter proved envelope can be set per picture.
  /// This is an upper limit, never a permission to move.
  private var positionBudget = 1.0
  public func setPositionBudget(_ metres: Double) { positionBudget = metres }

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
    gps = GPSStream()
    receiver = ReceiverRadius()
    clock = ExposureClock()
    speedCheck = SpeedCheck()
    visualSpeed = VisualSpeed()
    readings = VelocityGate()
    association = nil
    guard profile.speedCap.isFinite, profile.speedCap > 0, profile.wind.isFinite,
      profile.wind >= 0, (profile.speedCap + profile.wind).isFinite
    else { throw DroneFailure.refused("Invalid motion envelope") }
    speedEnvelope = max(2, profile.speedCap + profile.wind)
    packetTime = -.infinity
    sourceOrder = nil
    navigation = Navigation()
    lastTime = -.infinity
    calibrated = profile.lens.calibrated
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
      clock = ExposureClock()
      speedCheck = SpeedCheck()
      visualSpeed = VisualSpeed()
      dt_reset(engine.handle)
      receiver = ReceiverRadius()
      return failure
    }
    clock.advance(to: t)
    var telemetry = telemetry
    if let sample = telemetry {
      let ordered = sourceOrder.map { (sample.sourceOrder ?? 0) > $0 } ?? true
      if ordered && sample.receivedAt > packetTime && (0...0.15).contains(t - sample.receivedAt) {
        packetTime = sample.receivedAt
        sourceOrder = sample.sourceOrder
      } else {
        // Keep the flight phase for the landing and pad vetoes.
        telemetry?.velocity = nil
        telemetry?.attitude = nil
        telemetry?.height = nil
        telemetry?.gimbalPitch = nil
      }
    }
    // A faulty velocity must not steer patch search, navigation, hover
    // bridging or the packet clock. Grounded still requires raw evidence
    // of rest. Losing the receiver never grants take-off.
    let rawSpeed = telemetry?.velocity
    if telemetry?.flight != .grounded, let v = rawSpeed,
      !readings.permits(v, previous: association, time: t)
    {
      telemetry?.velocity = nil
    }
    let fixTime = gps.pending?.time
    let gpsFix = gps.take(at: t, tie: globeTie)
    lastTime = t
    var calibratedNoise: MotionNoise?
    if let noise = motionNoise, globeTie != nil, calibrated, frame.lens.calibrated,
      let pitch = telemetry?.gimbalPitch, gimbalRange.contains(pitch),
      navigation.advance(telemetry, at: t, launch: launchHeight, noise: noise, clock: clock)
    {
      calibratedNoise = noise
    } else {
      navigation = Navigation()
    }
    var estimate = visual(
      frame, telemetry: telemetry, engine: engine, lens: lens, failure: failure, rawSpeed: rawSpeed)
    if let weak = bridge.update(
      frame, telemetry, estimate,
      allowed: calibratedNoise == nil && calibrated && frame.lens.calibrated
        && gimbalRange.contains(telemetry?.gimbalPitch ?? .nan))
    {
      pending = nil
      dt_drop_bridge(engine.handle, t)
      return weak
    }
    // A propagated packet pose may seed search. It never replaces a
    // missing camera measurement or supplies clearance observations.
    if let noise = calibratedNoise, estimate.preciseCameraLock() {
      _ = navigation.observe(
        estimate, launch: launchHeight, fixed: dt_stats(engine.handle).anchored != 0, noise: noise)
    }
    if estimate.usableLock {
      evidence = estimate.source == .camera ? .camera : navigation.evidence
    }
    if telemetry?.flight == .flying, estimate.source == .camera {
      estimate = receiver.limit(estimate, fix: gpsFix, stamp: fixTime, speedCap: speedEnvelope)
      if estimate.source == .gps {
        evidence = .gps
        pending = nil
      }
    }
    if estimate.usableLock {
      estimate.requirePositionBound(below: positionBudget)
      dt_recover(engine.handle, estimate.usableLock ? 0 : 1)
      if !estimate.usableLock {
        evidence = .none
        pending = nil
        bridge = HoverBridge()
        return estimate
      }
      lastAccepted = estimate
    }
    if pending?.time == t {
      pending?.positionBound = estimate.positionBound(age: max(0, t - estimate.time))
    }
    return estimate
  }

  private func visual(
    _ frame: CameraFrame, telemetry: Telemetry?, engine: Engine, lens: DTLens,
    failure: PoseEstimate, rawSpeed: SIMD3<Double>?
  ) -> PoseEstimate {
    let t = frame.time
    var prior = DTPrior(
      velocity: DTVec(x: .nan, y: .nan, z: .nan),
      offset: DTVec(x: cameraOffset.x, y: cameraOffset.y, z: cameraOffset.z), altitude: .nan,
      pitch: .nan, gimbal: .nan, yaw: .nan, lag: clock.offset, sampleTime: .nan, hint: DTPose(),
      hasHint: 0,
      grounded: telemetry?.flight == .grounded ? 1 : 0,
      landing: telemetry?.flight == .landing ? 1 : 0)
    if let hint = navigation.camera(offset: cameraOffset)?.checked {
      prior.hint = hint
      prior.hasHint = 1
    }
    if let info = telemetry, (0...0.15).contains(t - info.receivedAt) {
      prior.lag -= t - info.receivedAt
      prior.sampleTime = info.receivedAt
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
    let camera = Pose(position: [p.p.x, p.p.y, p.p.z], rotation: [p.x, p.y, p.z, p.w])
    guard fit.support > 0, camera.checked != nil, fit.error.isFinite else {
      speedCheck = SpeedCheck()
      visualSpeed = VisualSpeed()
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
    let body = Pose(position: [b.p.x, b.p.y, b.p.z], rotation: [b.x, b.y, b.z, b.w])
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
    // A nonzero encoder reading that would put the airframe on
    // its side is rejected in dt_track (unchanged camera rotation).
    // Do not rotate a body velocity with that fallback. Wait for a
    // visual derivative before publishing any position in this case.
    let rejectedTilt = abs(prior.gimbal) > 0.01 && camera.rotation == body.rotation
    if rejectedTilt && velocity == nil {
      dt_commit(engine.handle, t, fit.error, 0)
      speedCheck = SpeedCheck()
      visualSpeed = VisualSpeed()
      pending = nil
      return failure
    }
    // Rotate the raw speed independently of the visual velocity. Only
    // accepted, spin-anchored metric chords may teach the relative clock.
    var packet: SIMD3<Double>?
    if !rejectedTilt, let v = rawSpeed, (v * v).sum() <= 9 {
      let candidate = VelocityGate.world(v, body.rotation)
      let valid = readings.observe(candidate, optical: velocity, fixed: result.usableLock)
      if valid && telemetry?.velocity != nil { packet = candidate }
    }
    if let velocity, let measured = packet {
      let delta = measured - velocity
      if (delta * delta).sum() < 0.04 {
        let sigma = max(0.08, motionNoise?.speed ?? 0)
        result.velocity = velocity + delta * (0.01 / (0.01 + sigma * sigma))
      }
    }
    let fixed = result.usableLock && dt_stats(engine.handle).anchored != 0 && fit.error < 0.1
    result.velocity = speedCheck.current(
      time: t, position: body.position, packet: packet, fused: result.velocity, fixed: fixed,
      lead: prior.lag)
    let speedSigma = speedCheck.sigma(
      time: t, packet: packet, optical: velocity, fused: result.velocity,
      precise: dt_stats(engine.handle).precise != 0, noise: motionNoise, lead: prior.lag,
      clock: clock, envelope: speedEnvelope)
    positionTerms = (fit.error, 0, 0, 0)
    if velocity == nil {
      // No visual derivative yet. Reserve the full motion envelope,
      // including in the exposure error, without trusting one packet.
      positionTerms.exposure = speedSigma * 0.08 / sqrt(3)
      result.error = hypot(result.error, positionTerms.exposure)
    }
    result.velocityError = speedSigma
    // Use the second moment of the actual fused velocity. A short
    // exposure interval can make the raw inter-frame estimate too slow.
    // A fresh registration has no visual derivative. Its timestamp
    // still carries the measured motion and the full clock uncertainty.
    if let fused = result.velocity ?? packet {
      let rmsSpeed = hypot(sqrt((fused * fused).sum()), result.velocityError)
      // Common residual video jitter and uncertainty in aligning the
      // motion integral are distinct. Without speed there is no offset
      // correction, but absolute exposure uncertainty still remains.
      let motion = packet == nil ? 0 : sqrt((fused * fused).sum()) * clock.sigma
      positionTerms.exposure = hypot(positionTerms.exposure, rmsSpeed * 0.08 / sqrt(3))
      positionTerms.clock = motion
      result.error = hypot(result.error, hypot(rmsSpeed * 0.08 / sqrt(3), motion))
    }
    // Compare complete capture errors after timing compensation. Adding
    // timing again to the inherited term on every picture would charge
    // the same jitter hundreds of times. A local fit cannot reduce it.
    positionTerms.floor = dt_floor(engine.handle, result.error)
    result.error = max(result.error, positionTerms.floor)
    result.restrictCapture(phase: telemetry?.flight)
    if !result.preciseCameraLock() { pending = nil }
    if let packet {
      clock.observe(
        time: t, position: [b.p.x, b.p.y, b.p.z], speed: packet, age: t - packetTime,
        fixed: result.preciseCameraLock() && dt_stats(engine.handle).anchored != 0)
    }
    dt_commit(engine.handle, t, result.error, result.usableLock ? 1 : 0)
    if !result.usableLock {
      speedCheck = SpeedCheck()
      visualSpeed = VisualSpeed()
      pending = nil
      result.state = .weak
    } else if fit.relative > 0, result.preciseCameraLock() {
      pending = DepthView(
        time: t, width: w, height: h, metres: map, lens: frame.lens, camera: camera,
        relativeError: fit.relative)
      pending?.texture = fit.texture
    }
    // Keep the endpoint fit out of the association loop. Its velocity
    // and bound describe motion now. Replacing the motion used to
    // align earlier packets feeds the same derivative into the next fit.
    if result.usableLock {
      association = result
      let stats = dt_stats(engine.handle)
      if let visual = visualSpeed.measure(
        time: t, position: body.position, optical: velocity, packet: packet,
        fixed: fixed && stats.precise != 0,
        differential: max(stats.innovation, dt_endpoint(engine.handle))),
        visual.radius < 3 * speedSigma
      {
        result.velocity = visual.velocity
        result.velocityError = visual.radius / 3
      }
    }
    acquired = true
    return result
  }

  // Read only after the timed call. These counters let replay tests
  // distinguish registrations from propagation through the local map.
  var audit: DTAudit? { engine.map { dt_audit($0.handle) } }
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
      evidence == .camera, let current = lastAccepted, current.preciseCameraLock(),
      current.time == lastTime,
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
