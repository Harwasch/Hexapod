import CTracking
import DroneKit
import Foundation

/// RMS errors for an independently characterized body velocity sensor.
/// A tracking session without this calibration cannot authorize coarse transit.
/// Scale, residual body bias and heading offset are correlated across samples.
public struct MotionNoise: Sendable {
  let speed, bias, scale, height, heading, yawWalk: Double
  public init?(
    speed: Double, bias: Double, scale: Double, height: Double, heading: Double, yawWalk: Double
  ) {
    guard
      [speed, bias, scale, height, heading, yawWalk].allSatisfy({
        $0.isFinite && $0 >= 1e-7 && $0 < 10
      }
      )
    else { return nil }
    self.speed = speed
    self.bias = bias
    self.scale = scale
    self.height = height
    self.heading = heading
    self.yawWalk = yawWalk
  }
}

private typealias V = SIMD3<Double>
private func length(_ v: V) -> Double { sqrt((v * v).sum()) }
private func square(_ x: Double) -> Double { x * x }
private func turn(_ v: V, _ a: Double) -> V {
  V(cos(a) * v.x - sin(a) * v.z, v.y, sin(a) * v.x + cos(a) * v.z)
}
private func wrap(_ a: Double) -> Double { atan2(sin(a), cos(a)) }

struct Navigation {
  enum Evidence: String { case camera, coast, gps, none }
  private var position = V.zero
  private var velocity = V.zero
  private var offset = 0.0
  private var altitudeOffset = 0.0
  private var last: Telemetry?
  private var lastCue = -Double.infinity
  private var lastGPS = -Double.infinity
  private var lastAbsolute = -Double.infinity
  private var reference: (SpinPosition, V, Double)?
  private var elapsed = 0.0
  private var displacement = V.zero
  private var path = 0.0
  private var noiseVariance = 0.0
  private var pressureVariance = 0.0
  private var headingVariance = 0.0
  private var startVariance = 0.0
  private var gpsInfluence = 0.0
  private var aligned = false
  private var hasGPS = false
  private var heading = 0.0
  private var inclination = 0.0
  private var rate = 0.0
  private var acceleration = 0.0
  private var packetLead = 0.0
  private var clockSigma = ExposureClock().sigma
  private var packetTime = -Double.infinity
  private var imageTime = -Double.infinity
  private(set) var evidence = Evidence.none
  private(set) var bearings = 0
  private(set) var distant = 0

  private func sigma(_ n: MotionNoise) -> Double {
    // White sensor noise integrates in variance, a fixed bias in distance.
    // A common gain and heading error act on the chord. Random yaw drift
    // also acts on the return leg, even when the chord is zero.
    let chord = hypot(displacement.x, displacement.z)
    let shared = square(n.bias * elapsed) + square(chord) * (square(n.scale) + headingVariance)
    let walk = square(n.yawWalk * path) * elapsed / 3
    return sqrt(startVariance + shared + walk + noiseVariance + pressureVariance) + gpsInfluence
  }

  mutating func advance(
    _ info: Telemetry?, at t: Double, launch: Double, noise n: MotionNoise,
    clock: ExposureClock = ExposureClock()
  )
    -> Bool
  {
    evidence = .none
    bearings = 0
    distant = 0
    guard let info, info.flight == .flying, (0...0.15).contains(t - info.receivedAt),
      let a = info.attitude, abs(a.y) < 1e5, abs(a.x) < 0.25, abs(a.z) < 0.25,
      let g = info.gimbalPitch, abs(g) <= Double.pi / 2,
      let v = info.velocity, length(v) < 3.5,
      let h = info.height, abs(h) < 100
    else {
      self = Navigation()
      return false
    }
    let dt = info.receivedAt - packetTime
    let previous = last
    let ordered = previous?.sourceOrder.map { (info.sourceOrder ?? 0) > $0 } ?? true
    guard !aligned || ((0.001...0.24).contains(dt) && ordered) else {
      self = Navigation()
      return false
    }
    last = info
    packetTime = info.receivedAt
    imageTime = t
    packetLead = clock.offset - (t - packetTime)
    clockSigma = clock.sigma
    heading = a.y + offset
    inclination = g
    if !aligned {
      velocity = turn(v, heading)
      return true
    }
    guard let oldYaw = previous?.attitude?.y, let oldPitch = previous?.gimbalPitch else {
      self = Navigation()
      return false
    }
    let delta = wrap(a.y - oldYaw)
    let next = turn(v, heading)
    let height = launch + h - altitudeOffset
    acceleration = max(0.7 * acceleration, length(next - velocity) / dt)
    let step = (velocity + next) * (dt / 2)
    let vertical = height - (position.y + step.y)
    guard abs(delta) < 2 * dt + 0.04, abs(g - oldPitch) < 0.06 + 3 * dt,
      length(next - velocity) < 0.12 + 4 * dt,
      abs(vertical) < min(0.30, 0.06 + 4 * n.height)
    else {
      self = Navigation()
      return false
    }
    let lag = min(1, max(0, packetLead / dt))
    rate = abs(delta) / dt
    heading -= delta * lag
    inclination -= (g - oldPitch) * lag
    elapsed += dt
    displacement += step
    path += hypot(step.x, step.z)
    position += step
    let white = square(dt * n.speed)
    noiseVariance += white
    pressureVariance += white + square(abs(step.y) * n.scale)
    let gain = pressureVariance / (pressureVariance + square(n.height))
    position.y += gain * vertical
    pressureVariance *= 1 - gain
    velocity = next
    return true
  }

  // A local position fix constrains scale and heading. Losing the camera
  // never starts a new heading reference from a compass or a GPS point.
  mutating func observe(_ estimate: PoseEstimate, launch: Double, fixed: Bool, noise n: MotionNoise)
    -> Bool
  {
    guard estimate.usableLock, estimate.source == .camera, estimate.time == imageTime,
      let body = estimate.body, let last, let h = last.height, let v = last.velocity,
      let yaw = last.attitude?.y
    else {
      return false
    }
    let q = body.rotation
    let angle = atan2(-2 * (q.x * q.z + q.w * q.y), 1 - 2 * (q.x * q.x + q.y * q.y))
    let delta = wrap(angle - heading)
    let lag = velocity * packetLead
    let innovation = body.position + lag - position
    if aligned
      && (abs(delta) > 0.18
        || length(innovation) > min(1.5, 0.10 + 3 * (sigma(n) + estimate.error)))
    {
      return false
    }
    if !aligned && !fixed { return false }
    lastCue = estimate.time
    evidence = .camera
    if fixed {
      let k = aligned ? (rate < 0.15 ? 0.22 : 0.015) : 1.0
      offset += k * delta
      heading += k * delta
      velocity = turn(v, yaw + offset)
      let correction = launch + h - body.position.y - velocity.y * packetLead
      altitudeOffset += k * (correction - altitudeOffset)
      if !aligned || elapsed > 1 || estimate.error < sigma(n) {
        position = body.position + velocity * packetLead
        startVariance = square(estimate.error) + square(n.speed * packetLead)
        // Heading error is correlated across the flight. Only the
        // fraction of a new observation actually fused contributes
        // its exposure timing uncertainty.
        let floor = square(max(n.heading, 0.005))
        let prior = max(0, headingVariance - floor)
        headingVariance = floor + square(1 - k) * prior + square(k * rate * clockSigma)
        // The uncertainty of the pressure datum is common to all
        // subsequent heights. Only independent noise averages down.
        startVariance += square(n.height)
        pressureVariance = 0
        noiseVariance = 0
        path = 0
        elapsed = 0
        displacement = .zero
        gpsInfluence = 0
        reference = nil
      } else {
        position += innovation * 0.25
      }
      aligned = true
    } else {
      // The local chain uses the same speed sensor. Its information is
      // correlated. It can correct an innovation but cannot reset variance.
      let k = min(0.25, square(sigma(n)) / (square(estimate.error) + square(sigma(n))))
      position += innovation * k
    }
    return true
  }

  mutating func fix(_ point: SpinPosition, time: Double, noise n: MotionNoise) {
    guard aligned, time > lastGPS, time > (reference?.2 ?? -.infinity),
      (0...0.25).contains(imageTime - time),
      point.horizontalError < 10, point.verticalError < 15
    else { return }
    let innovation = point.position - position
    let error = sigma(n)
    // Repeated readings share the same satellite and tie errors. Spend
    // information at most once per decorrelation interval. Never reset
    // the camera/odometry uncertainty from GPS alone.
    if hypot(innovation.x, innovation.z) < min(3, 3 * hypot(error, point.horizontalError)),
      abs(innovation.y) < min(3, 3 * hypot(error, point.verticalError))
    {
      let fraction = min(1, (time - lastAbsolute) / 10)
      let correction = point.correction(from: position, error: error) * fraction
      position += correction
      gpsInfluence += length(correction)
      lastAbsolute = time
      lastGPS = time
      lastCue = max(lastCue, time)
      hasGPS = true
      reference = nil
      return
    }
    // After a step in the reported location, discard its absolute value.
    // A second consistent sample can check *relative* displacement only.
    // Do not allow this to renew the absolute GPS lock or reduce drift.
    defer { reference = (point, position, time) }
    guard hasGPS, let (old, origin, then) = reference, (0.1...1.2).contains(time - then) else {
      return
    }
    let measured = point.position - old.position
    let predicted = position - origin
    // Re-stamping the same corrupted coordinate provides no displacement.
    guard length(measured) > 0.001 else { return }
    let residual = measured - predicted
    guard length(residual) < min(0.4, 3 * hypot(point.horizontalError, old.horizontalError)) else {
      return
    }
    let variance = square(point.horizontalError) + square(old.horizontalError)
    let gain = min(0.05, square(n.speed * (time - then)) / variance)
    position += residual * gain
    gpsInfluence += length(residual) * gain
    lastGPS = time
    lastCue = max(lastCue, time)
  }

  func camera(offset arm: SIMD3<Double>) -> Pose? {
    guard aligned, hasGPS else { return nil }
    let a = -heading / 2
    let b = inclination / 2
    let q = SIMD4(cos(a) * sin(b), sin(a) * cos(b), -sin(a) * sin(b), cos(a) * cos(b))
    let lever = V(
      arm.x, cos(inclination) * arm.y - sin(inclination) * arm.z,
      sin(inclination) * arm.y + cos(inclination) * arm.z)
    return Pose(position: position - velocity * packetLead + turn(lever, heading), rotation: q)
  }

  /// A pose from older stereo landmarks is a local camera measurement.
  /// It shares their global drift. Do not feed it back as an absolute
  /// registration, recalibrate yaw or release the GPS safety allowance.
  func resection(_ field: DTField, prior: PoseEstimate, offset arm: SIMD3<Double>) -> PoseEstimate?
  {
    guard prior.source == .gps, prior.usableLock, prior.time == imageTime,
      field.valid > 0, field.inliers >= 24, field.cells >= 5, (0...1.48).contains(field.rms),
      let centre = prior.body?.position
    else { return nil }
    let confidence = min(
      prior.confidence,
      min(Double(field.inliers) / 50, Double(field.cells) / 8) / (1 + 0.16 * field.rms * field.rms))
    guard confidence > 0.5 else { return nil }
    let p = field.resection
    let q = SIMD4(p.x, p.y, p.z, p.w)
    guard abs((q * q).sum() - 1) < 1e-5 else { return nil }
    let camera = Pose(position: V(p.p.x, p.p.y, p.p.z), rotation: q)
    func cross(_ a: V, _ b: V) -> V {
      V(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x)
    }
    let u = V(q.x, q.y, q.z)
    let position = camera.position - arm - cross(u, arm * q.w + cross(u, arm)) * 2
    let residual = length(position - centre)
    guard residual <= 0.08 else { return nil }
    let s = sin(-inclination / 2)
    let c = cos(-inclination / 2)
    let rotation = SIMD4(p.x * c + p.w * s, p.y * c + p.z * s, p.z * c - p.y * s, p.w * c - p.x * s)
    let body = Pose(position: position, rotation: rotation)
    // A local resection can improve relative motion but cannot shrink
    // the absolute radius inherited from GPS at the last map update.
    let shared = prior.positionBound(age: 0) / 3
    return PoseEstimate(
      time: imageTime, state: .locked, body: body, camera: camera, velocity: prior.velocity,
      error: shared + residual, confidence: confidence, source: .camera,
      velocityError: prior.velocityError)
  }

  mutating func coast(_ field: DTField, noise n: MotionNoise) -> PoseEstimate? {
    guard aligned, hasGPS, field.valid >= 0 else { return nil }
    bearings = Int(field.matches)
    distant = Int(field.distant)
    if field.valid > 0 {
      lastCue = imageTime
      if field.distant >= 12 && rate < 0.12 {
        // Only a small rotation innovation is observable from far
        // bearings. Limit each correction and preserve absolute yaw error.
        let k = min(0.06, square(n.heading) / max(1e-8, square(field.angularError)))
        let correction = max(-0.0002, min(0.0002, k * field.yaw))
        offset += correction
        heading += correction
        headingVariance += square(correction)
      }
    }
    let age = imageTime - lastCue
    let speedError = hypot(n.speed, length(velocity) * sqrt(headingVariance + square(n.scale)))
    let timing = hypot(length(velocity), speedError) * hypot(clockSigma, 0.08 / sqrt(3))
    let error = hypot(sigma(n), timing)
    guard age >= 0, age <= 0.5, error.isFinite, error < 5 else { return nil }
    let confidence = min(0.85, 1 / (1 + speedError * 3 + age + 0.1 * error))
    let q = SIMD4(0, sin(-heading / 2), 0, cos(heading / 2))
    let body = Pose(position: position - velocity * packetLead, rotation: q)
    evidence = field.valid == 0 && lastAbsolute == lastCue ? .gps : .coast
    return PoseEstimate(
      time: lastCue, state: confidence > 0.5 ? .locked : .weak, body: body,
      velocity: velocity, error: error, confidence: confidence, source: .gps,
      velocityError: hypot(speedError + n.bias, acceleration * (abs(packetLead) + clockSigma)))
  }
}
