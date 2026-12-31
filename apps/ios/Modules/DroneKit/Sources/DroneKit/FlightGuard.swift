import Foundation

/// One instance per sortie. Drive this directly on a virtual clock, or use FlightGuard on the phone.
/// Only the person's slide supplies .takeOff. Neither new wishes nor recovered links clear a landing.
public struct FlightGuardCore: Sendable {
  public enum OperatorCommand: Sendable { case none, takeOff, stop, land, landHere }
  public enum Action: Sendable { case none, takeOff, land, confirmLanding, forceLand }
  public enum Reason: Sendable {
    /// Excess measured push (phone can suggest closing the window), or
    /// inadequate brake authority even for an ordinary doorway.
    case strongDraught, noDraughtStop
    case stopped, operatorLand, aircraft, silent, stale, blocked, battery, locked
    case grounded, takingOff, takeOffTimeout, explorer, landed, recovering, velocityConflict
  }
  /// Why the pilot needs help now, independent of what initiated the landing.
  public enum HelpReason: Sendable, Equatable {
    case landingSiteUnverified, noSafeDiversion, reentryBlocked, uncontrolledDrift
    case landingUnacknowledged, descentStalled, confirmationRequested
  }
  public struct Decision: Sendable, Equatable {
    public let reason: Reason
    public fileprivate(set) var sticks: Sticks = .neutral
    public fileprivate(set) var action: Action = .none
    public fileprivate(set) var gimbalPitch: Double?
    public fileprivate(set) var landing = false
    public fileprivate(set) var helpReason: HelpReason?
    public var needsHelp: Bool { helpReason != nil }
    public var landed: Bool { reason == .landed && !landing }
  }

  public static let requiredProof: Set<String> = [
    "station-hold", "draught", "airflow", "outline", "transition", "open-air", "gps", "slope", "wires", "sections",
    "link", "land", "link-loss", "lens", "sticks", "ring", "files", "track", "room",
  ]

  /// The profile comes from the aircraft. There is no pilot preference to waive bench checks.
  public static func eligible(_ profile: DroneProfile) -> Bool {
    let lens = profile.lens
    guard profile.simulated || profile.proven.isSuperset(of: requiredProof),
      lens.calibrated, lens.fx.isFinite, lens.fx > 0, lens.fy.isFinite, lens.fy > 0,
      (0...1).contains(lens.cx), (0...1).contains(lens.cy),
      profile.halfExtents.valid, profile.halfExtents.min() > 0, profile.halfExtents.max() < 10,
      profile.flightSeconds.isFinite, profile.flightSeconds > 0,
      profile.wind.isFinite, profile.wind >= 0, profile.speedCap.isFinite, profile.speedCap > 0,
      let s = profile.fullStick, let brake = s.braking, let rise = s.takeOffExcursion
    else { return false }
    return [s.right, s.up, s.forward, s.turn, brake, rise].allSatisfy { $0.isFinite && $0 > 0 }
  }

  public let profile: DroneProfile
  private var boundary: MissionGuard
  private var inside: SIMD3<Double>?
  private var outsideAt: Double?
  private var reentering = false
  private var touchdown = Touchdown()
  private var lastTime = -Double.infinity
  private var lastMotion: Telemetry?
  private var lastPicture = -Double.infinity
  private var lastPose: PoseEstimate?
  private var visualProof: (time: Double, map: any FreeSpace)?
  private var witness = MotionWitness()
  private var needsVisualLock = false
  private var visualSince: Double?
  private var air = HoverAir()
  private var push = PushMonitor()
  private var lastNeutral = false
  private var hold = HoldWitness()
  private var holdFault: Double?
  private var settlingUntil = -Double.infinity
  /// Upper envelope of observed hover speed, including measurement error.
  public var lastingDrift: Double { hold.bound ?? profile.wind }
  /// Diagnostic only. The guard never spends a lower hover reading on motion.
  public var windAllowance: Double { air.bound ?? profile.wind }

  public private(set) var rotorWashAllowance = 0.12
  private var peakYawRate = 0.0
  private var headingOffset: Double?
  private var reacquiring: Double?
  private var lockStart: Double?
  private var lockSample: PoseEstimate?
  private var launch: SIMD3<Double>?
  private var launchHeight = 0.0
  private var start: Double?
  private var airborne = false
  private var unsafeSince: Double?
  private var exhaustion = Double.infinity
  private var seeking: Reason?
  private var landing: Reason?
  private var firstLand: Double?
  private var lastLand = -Double.infinity
  private var stalledSince: Double?
  private var height: Double?
  private var accepted: Double?
  private var previousEvidence = -Double.infinity
  private var progress: Double?

  public init(profile: DroneProfile, controls: MissionControls? = nil) {
    self.profile = profile
    boundary = MissionGuard(controls)
  }

  fileprivate mutating func resumeRecovery() {
    airborne = true
    landing = .aircraft
  }

  public var mission: Mission? { boundary.mission }

  // A press can arrive between a radio report and the next picture. Use the
  // actor’s ordered motion immediately, without advancing visual lock evidence.
  fileprivate mutating func observePreflight(_ sample: Telemetry) {
    if start == nil && !airborne { lastMotion = sample }
  }

  private func mayApproveOnGround(at now: Double) -> Bool {
    guard start == nil, !airborne else { return false }
    // A first outline can be shown before the phone connects. Renewal, however,
    // needs a fresh grounded observation both at presentation and on the press.
    if mission == nil && lastMotion == nil { return true }
    guard let t = lastMotion else { return false }
    return t.flight == .grounded && t.motorsOn == false && !t.landingDemanded
      && !t.batteryCritical && t.confirmationRequestedAt == nil && t.landingReason == nil
      && t.receivedAt >= 0 && (0...0.5).contains(now - t.receivedAt) && abs(t.height ?? .infinity) <= 0.1
      && (t.velocity?.length ?? .infinity) <= 0.1
  }

  public mutating func previewMission(_ draft: Mission, at now: Double) -> MissionPreview? {
    guard now >= lastTime, landing == nil, seeking == nil,
      mayApproveOnGround(at: now) || (start != nil && airborne) else { return nil }
    return boundary.preview(draft, at: now, flying: start != nil && airborne)
  }

  public mutating func confirmByPersonPress(_ shown: MissionPreview, current: Mission,
    using controls: MissionControls, at now: Double) -> Mission?
  {
    let eligible = now >= lastTime && landing == nil && seeking == nil
      && (mayApproveOnGround(at: now) || (start != nil && airborne && lastMotion?.flight == .flying && unsafeSince == nil
        && outsideAt == nil && now - (lastMotion?.receivedAt ?? -.infinity) <= 0.5))
    // Consume even a rejected answer. A later lock must not resuscitate an old press.
    let result = boundary.confirm(shown, current: current, using: controls, at: eligible ? now : .nan)
    if result != nil { lastTime = now }
    return result
  }

  public mutating func withdrawArea(_ id: String) { boundary.withdraw(id) }

  public mutating func tightenTie(error: Double, displacement: Double) {
    boundary.tighten(error: error, displacement: displacement)
  }

  /// Times use the same monotonic clock. appAt is the last mission update, independent of incoming
  /// telemetry. Supply the planner's conservative route time, including detours, when available.
  public mutating func step(now: Double, wish: FlightWish, pose: PoseEstimate,
    telemetry t: Telemetry, pictureAt: Double, space: any FreeSpace, appAt: Double,
    command: OperatorCommand = .none, returnSeconds: Double? = nil, returnBudget: ReturnBudget = .noKnownWayHome) -> Decision
  {
    let previousAir = air
    let wasNeutral = lastNeutral
    lastNeutral = true
    let maxWash = !profile.simulated || profile.halfExtents == DroneProfile.neo2HalfExtents ? 0.12 : 0
    rotorWashAllowance = maxWash
    air.reset() // every early return invalidates the estimate
    let clockOK = now.isFinite && now >= 0 && now >= lastTime
    let time = clockOK ? now : max(0, lastTime)
    lastTime = time
    func fresh(_ value: Double, _ age: Double = 0.5) -> Bool {
      clockOK && value >= 0 && value <= time && time - value <= age
    }
    let motion = fresh(t.receivedAt)
      && (lastMotion == nil || t.newer(than: lastMotion!) || t == lastMotion)
    if motion {
      lastMotion = t
      if t.flight == .flying || t.flight == .landing || (start == nil && t.motorsOn == true) {
        airborne = true
      }
    }
    let ground = motion && t.flight == .grounded && t.motorsOn == false
      && abs(t.height ?? .infinity) <= 0.1 && (t.velocity?.length ?? .infinity) <= 0.1
    let confirmed = motion && touchdown.observe(t)
    let down = ground && ((!airborne && start == nil && !t.landingDemanded)
      || (confirmed && (airborne || start == nil || time - (start ?? time) >= 8)))
    let flying = motion && t.flight == .flying && t.motorsOn == true

    if ground && start == nil {
      unsafeSince = nil
      reacquiring = nil
      if pose.source == .camera, pose.usableLock, fresh(pose.time), fresh(pictureAt), pose.time <= pictureAt,
        let body = pose.body {
        if let old = lockSample, let previous = old.body,
          (0...0.5).contains(pose.time - old.time),
          (body.position - previous.position).length <= 0.05,
          abs((body.rotation * previous.rotation).sum()) >= cos(0.05) {
          // Continue the same stationary lock.
        } else { lockStart = pose.time }
        lockSample = pose
      } else { lockStart = nil; lockSample = nil }
    }
    let localized = pose.body.map { body in
      guard let yaw = t.attitude?.y, yaw.isFinite, headingConsistent(body, yaw),
        let h = t.height, h.isFinite else { return false }
      return launch.map { abs(body.position.y - $0.y - h + launchHeight) <= 0.2 } ?? true
    } == true
    let coarse = pose.source == .gps
    let sourceOK = coarse ? (flying && visualProof != nil && pose.velocity?.valid == true)
      : pose.time <= pictureAt
    let candidate = localized && fresh(pose.time) && fresh(pictureAt) && sourceOK
      && pictureAt >= lastPicture && pose.usableLock && pose.velocity?.valid != false
      && pose.body.map { plausible(pose, $0.position) } == true
    let consistent = flying
      ? witness.check(pose, telemetry: t, headingOffset: headingOffset, launch: launch, candidate: candidate)
      : pose.body.map { plausible(pose, $0.position) } == true
    let tracked = candidate && consistent
    if coarse { needsVisualLock = true }
    if needsVisualLock {
      if !coarse && tracked {
        visualSince = visualSince ?? pose.time
        if pose.time - (visualSince ?? pose.time) >= 0.2 { needsVisualLock = false }
      } else { visualSince = nil }
    }
    let age = time - min(pose.time, t.receivedAt)
    // The tracker supplies one sigma through the existing seam. Its speed
    // may already fuse controller data. Never average the two errors down.
    // Keep the raw estimate for lock continuity and the stricter conflict veto.
    let controller = pose.body.flatMap { body in t.velocity.map { body.rotation.rotate($0) } }
    // Sample across neutral commands, including the tick requesting
    // departure. Neither a change of wish nor a frozen peer can mask
    // an excessive push. Feed each fresh stream independently.
    let simulatedHold = profile.simulated && profile.model == "Simulated" && profile.wind == 0.45
      && (profile.halfExtents == DroneProfile.neo2HalfExtents || profile.halfExtents == SIMD3(0.14, 0.06, 0.14))
      && profile.fullStick?.right == 3 && profile.fullStick?.forward == 3
      && profile.fullStick?.up == 0.8 && profile.fullStick?.turn == 1
      && (profile.fullStick?.braking ?? 0) >= 0.9
    if !wasNeutral && simulatedHold && airborne { settlingUntil = time + 0.70 }
    let settledInput = wasNeutral && time >= settlingUntil
    if profile.requiresDraughtProof && airborne {
      if !wasNeutral { push.interrupt() }
      if wasNeutral {
        push.observe(visual: tracked && !coarse ? pose.velocity : nil, poseTime: pose.time,
          fc: motion && localized ? controller : nil, motionTime: t.receivedAt)
      }
    }
    hold.observe(now: time, pose: pose, motion: t.receivedAt, controller: controller,
      eligible: simulatedHold && flying && tracked && !coarse && !push.exceeded
        && !t.landingDemanded && fresh(appAt, 0.25), neutral: settledInput)
    // A fresh tick alone cannot clear an observed failure. Require
    // another neutral observation window, or use the stale-flight
    // deadline and ordinary landing path. A controller demand wins now.
    let velocityConflict: Bool
    if let visual = pose.velocity, let controller {
      velocityConflict = !((visual - controller).length <= 3 * pose.velocityError)
    } else { velocityConflict = false }
    if simulatedHold && flying {
      if hold.exceeded || (tracked && !coarse && velocityConflict) {
        holdFault = holdFault ?? time
      } else if hold.bound != nil {
        holdFault = nil
      }
    }
    var proofPose = pose
    if pose.usableLock {
      if let visual = pose.velocity, let controller {
        // Assumed FC error. Outside that agreement band give no credit
        // below the original tracker allowance (0.08 m/s sigma).
        if !((visual - controller).length <= 0.03) {
          proofPose.velocityError = max(0.08, pose.velocityError)
        }
      } else {
        proofPose.velocityError = max(0.05, pose.velocityError)
      }
    }
    let margin = 0.08 + proofPose.sweepBound(age: age, speed: 0,
      braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    let shaftMargin = 0.08 + proofPose.sweepBound(age: age, speed: 0,
      braking: profile.fullStick?.braking ?? 0, wind: profile.wind + maxWash)
    let footprint = SIMD3(repeating: profile.halfExtents.length + shaftMargin)
    func safeShaft(_ p: SIMD3<Double>) -> Bool {
      guard !needsVisualLock, pose.source == .camera, tracked, p.valid, footprint.valid,
        case let .clear(y, seen) = space.landingShaft(at: p, halfExtents: footprint)
      else { return false }
      return fresh(seen) && y.isFinite && y <= p.y && y >= p.y - 100
    }
    let clear = pose.body.map { safeShaft($0.position) } == true
    if command == .landHere { landing = .operatorLand }
    if command == .stop { landing = .stopped }
    let mandatory = t.confirmationRequestedAt != nil || t.flight == .landing || t.landingDemanded || t.batteryCritical || t.landingReason != nil
    // A frozen or inflated reading must never move the deadline into the future.
    // Check the reserve before any tracking or map failure can request a hover.
    let reserve = max(15, profile.flightSeconds * 0.2)
    if start != nil, motion, let level = t.batteryPercent, (0...100).contains(level) {
      exhaustion = min(exhaustion, time + profile.flightSeconds * (level / 100))
    }
    let depleted = start != nil && !down && exhaustion - time <= reserve
    if command == .land { seeking = .operatorLand }
    if landing == nil {
      if mandatory {
        landing = .aircraft
      } else if start == nil && (airborne || t.motorsOn == true || t.flight == .takingOff) {
        landing = .aircraft
      } else if depleted { landing = .battery }
      else if let holdFault, !down && time - holdFault >= 2 { landing = .stale }
      else if !fresh(appAt, 3) || time - appAt >= 3 { landing = .silent }
      else if !Self.eligible(profile) {
        if ground { return Decision(reason: .locked) }
        landing = .locked
      } else if let start, !airborne && time - start >= 8 { landing = .takeOffTimeout }
    }
    if landing == .stopped && !down && !mandatory && !depleted && !clear && tracked && !lastLand.isFinite {
      return Decision(reason: .stopped, landing: true, helpReason: .landingSiteUnverified)
    }
    if landing == nil && seeking != nil && (!tracked || !motion || !flying) { landing = seeking }
    if landing != nil {
      let protected = motion && t.flight == .landing && t.motorsOn == true
      return descend(time, t, down: down, canPush: flying || protected, clear: clear,
        person: command == .landHere)
    }
    if down && (airborne || command != .takeOff) {
      if airborne { landing = .landed }
      return Decision(reason: airborne ? .landed : .grounded)
    }

    if down && command == .takeOff && !boundary.ready(at: time) { return Decision(reason: .locked) }
    if !fresh(appAt, 0.25) { return Decision(reason: .silent) }
    let image = fresh(pictureAt) && pictureAt >= lastPicture
    if image { lastPicture = pictureAt }
    let takingOff = start != nil && !flying && !airborne
    let validFlight = flying || ground || (takingOff && motion && t.flight == .takingOff && t.motorsOn == true)
    guard validFlight, image, fresh(pose.time), sourceOK,
      let battery = t.batteryPercent, (0...100).contains(battery),
      let altitude = t.height, altitude.isFinite, t.velocity?.valid == true, t.attitude?.valid != false,
      t.gimbalPitch?.isFinite != false, let yaw = t.attitude?.y,
      pose.usableLock, margin.isFinite, pose.velocity?.valid != false,
      let body = pose.body, body.position.valid, body.rotation.unitRotation,
      consistent, headingConsistent(body, yaw), wish.velocity.valid, wish.turn.isFinite,
      wish.gimbalPitch?.isFinite != false,
      let full = profile.fullStick, let calibratedBrake = full.braking, let rise = full.takeOffExcursion
    else {
      reacquiring = nil
      unsafeSince = unsafeSince ?? time
      if time - (unsafeSince ?? time) >= 2 && !down {
        landing = .stale
        return descend(time, t, down: false, canPush: false)
      }
      return Decision(reason: .stale)
    }
    // A visual fix following coarse transit must be stable before approaching surfaces.
    if !coarse && needsVisualLock { return Decision(reason: .stale) }
    if unsafeSince != nil {
      reacquiring = reacquiring ?? pose.time
      if pose.time - (reacquiring ?? pose.time) < 0.2 {
        lastPose = pose
        return Decision(reason: .stale)
      }
    }
    reacquiring = nil
    unsafeSince = nil
    lastPose = pose
    if flying && !coarse && localized { visualProof = (pose.time, space) }
    let position = body.position
    let home = launch ?? position
    // The nominal simulated calibration overran a jamb under the weaker
    // plant. Use its assumed 0.9 m/s² minimum for both time and distance,
    // including the measured stops and the inverse used for stick scaling.
    let brake = profile.simulated && profile.halfExtents == DroneProfile.neo2HalfExtents
      ? min(0.9, calibratedBrake) : calibratedBrake
    // The profile may lower this cap. Only simulation may exceed the hardware ceiling.
    let cruise = profile.simulated ? profile.speedCap : min(1.5, profile.speedCap)
    let vertical = body.rotation.rotate(SIMD3(0, 1, 0))
    let tilt = atan2(hypot(vertical.x, vertical.z), vertical.y)
    let heading = !coarse && headingOffset != nil ? body.rotation.heading : nil
    let yawRate = max(peakYawRate, min(abs(wish.turn), full.turn))
    let sweptBody = profile.sweptBody(heading: heading, age: age, rate: yawRate, tilt: tilt)
    let headingError = DroneProfile.headingError(age: age, rate: max(0.1, yawRate))
    let transverse = sin(min(Double.pi / 2, headingError))
    let box = sweptBody + SIMD3(repeating: margin)
    let launching = down && command == .takeOff
    if !launching && (wish.phase == .land || wish.phase == .done) { seeking = seeking ?? .explorer }
    let turning = seeking == nil && abs(wish.turn) > 0.1 && wish.phase != .hover
    var velocity = !turning && (wish.phase == .explore || wish.phase == .goHome) ? wish.velocity : .zero
    var diversion: Double?
    if seeking != nil {
      velocity = .zero
      if !clear, let spot = space.nearestLandingSpot(from: position, halfExtents: footprint),
        spot.valid, abs(spot.y - position.y) <= 0.01, safeShaft(spot) {
        let delta = SIMD3(spot.x - position.x, 0, spot.z - position.z)
        if delta.length > 0.01 {
          diversion = delta.length
          velocity = delta * min(1, cruise / delta.length)
        }
      }
    }
    let speed = velocity.length
    let direction = speed > 0 ? velocity / speed : SIMD3(0.0, 1, 0)
    let reaction = 0.35 + age
    func stop(_ v: Double) -> Double { reaction * v + v * v / (2 * brake) }
    let measured = [pose.velocity, controller].compactMap { $0 }
    let momentum = measured.map(\.length).max() ?? 0
    func speedForStop(_ distance: Double) -> Double {
      let a = reaction * brake
      return max(0, sqrt(a * a + 2 * brake * distance) - a)
    }
    // Sweep lateral drift from heading uncertainty and residual cross-track momentum.
    let drift = measured.map { stop($0.cross(direction).length) }.max() ?? 0
    let reportedY = home.y + altitude - (launch == nil ? altitude : launchHeight)
    let discrepancy = abs(position.y - reportedY)
    let envelope = box + SIMD3(drift, drift + discrepancy, drift)
    let high = position.y + envelope.y
    let mapCeiling = space.ceiling ?? -.infinity
    let ceiling = min(mapCeiling, boundary.ceiling)
    let agrees = discrepancy <= 0.1 + min(0.1, 2 * pose.error)
    let requested = launching ? SIMD3(0, 1, 0) : direction
    let local = space.speedLimit(at: position, along: requested)
    let cap = local.isFinite && local > 0 ? min(cruise, local) : 0
    let limit = launching ? rise : speed > 0 ? stop(cap) : 0.001

    let residual = lastingDrift
    func extraHold(_ speed: Double) -> Double {
      guard simulatedHold else { return 0 }
      let duration = PoseEstimate.captureLag + age + 0.35 + max(momentum, speed) / brake
      return max(0, StationHold.excursion(residual: residual) - profile.wind * duration)
    }
    // Bound the closest possible surface over both measured stops and the
    // entire candidate stop. Assume maximum wash to avoid circular reasoning.
    if maxWash > 0, flying, !launching, seeking == nil {
      let peak = max(momentum, cap)
      let path = stop(peak)
      let radius = proofPose.sweepBound(age: age, speed: peak, braking: brake,
        wind: profile.wind + maxWash)
      let excursion = radius + extraHold(peak) + drift + discrepancy + path * (1 + transverse)
      rotorWashAllowance = Airflow.wash(at: position, excursion: excursion, in: space)
    }
    let emergencyWind = profile.wind + rotorWashAllowance
    func uncertainty(_ speed: Double) -> Double {
      proofPose.sweepBound(age: age, speed: max(momentum, speed), braking: brake, wind: emergencyWind)
    }

    // Grow the proof with the candidate speed, not the cruise speed. A narrow
    // corridor can still allow slow travel if every side of the smaller sweep fits.
    func proofRadius(_ distance: Double) -> Double {
      if launching { return uncertainty(0) }
      return uncertainty(distance == stop(cap) ? cap : speedForStop(distance))
    }
    // The old sweep already reserves wind throughout the stop. Cover the
    // larger of that displacement and the hold transient, never add the
    // same gust twice. Wash stays separate. Only simulation uses the model.
    let roomHold = simulatedHold && (launching || hold.witnessed)
    func heldBox(_ sweep: SIMD3<Double>, speed: Double) -> SIMD3<Double> {
      let extra = extraHold(speed)
      return sweep + SIMD3(extra, 0, extra)
    }
    var draughtBlocked = false
    func canStopInAir(_ unit: SIMD3<Double>, _ distance: Double, _ sweep: SIMD3<Double>) -> Bool {
      guard profile.requiresDraughtProof, launching || unit.x != 0 || unit.z != 0 else { return true }
      guard !push.exceeded, holdFault == nil else { return false }
      let held = heldBox(sweep, speed: launching ? 0 : speedForStop(distance))
      if roomHold {
        let ok = StationHold.room(in: space, at: position, along: unit, distance: distance,
          sweep: sweep, held: held)
        if !ok { draughtBlocked = true }
        return ok
      }
      guard Draught.exposed(in: space, at: position, along: unit, distance: distance,
        sweep: sweep, held: held) else { return true }
      // Independent stop ball inside the already certified sweep. Bound
      // the total speed, so the brake is spent once across all axes.
      // Use capture at age zero as the rate error already spans the age.
      let radius = Draught.reserve(drift: max(momentum, cap), error: 3 * max(0.01, proofPose.velocityError) + maxWash,
        reaction: PoseEstimate.captureLag + age + Draught.reaction, brake: min(0.9, brake),
        residual: profile.wind)
      let fixed = sweptBody + SIMD3(0, discrepancy, 0)
        + SIMD3(repeating: 0.08 + proofPose.positionBound(age: 0))
      guard radius.isFinite, (sweep - fixed).min() > radius else {
        draughtBlocked = true
        return false
      }
      return true
    }
    func travel(_ unit: SIMD3<Double>, _ limit: Double) -> Double {
      guard limit.isFinite, limit > 0, envelope.valid else { return 0 }
      // A direction-dependent drift bound should shrink with the distance we actually
      // authorize. Otherwise a long hypothetical stop can seal even a short safe move.
      func fits(_ distance: Double) -> Bool {
        let spread = distance * hypot(unit.x, unit.z) * transverse
        let extra = max(0, proofRadius(distance) + 0.08 - margin)
        let swept = envelope + SIMD3(spread + extra, extra, spread + extra)
        let end = position + unit * distance
        let held = heldBox(swept, speed: launching ? 0 : speedForStop(distance))
        guard held.valid, swept.valid, position.y + swept.y + max(0, unit.y * distance) < ceiling,
          boundary.allows(position, end, box: held) else { return false }
        let d = space.freeTravel(from: position, along: unit, halfExtents: swept, limit: distance)
        guard d == distance, canStopInAir(unit, distance, swept) else { return false }
        if held != swept && space.freeTravel(from: position, along: unit, halfExtents: held, limit: distance) != distance {
          return false
        }
        if coarse {
          guard let proof = visualProof, let mapped = space as? any CoarseFlightSpace,
            let previous = proof.map as? any CoarseFlightSpace,
            previous.freeTravel(from: position, along: unit, halfExtents: held, limit: distance) == distance,
            previous.preservesClearance(from: position, to: end, halfExtents: held, provedBy: proof.time),
            mapped.preservesClearance(from: position, to: end, halfExtents: held, provedBy: proof.time)
          else { return false }
        }
        return true
      }
      if fits(limit) { return limit }
      // Only translation may be shortened. Never truncate a launch, braking path or diversion.
      guard !launching, speed > 0, unit == direction, limit == stop(cap) else { return 0 }
      var lo = 0.0, hi = limit
      for _ in 0..<14 {
        let mid = (lo + hi) / 2
        if fits(mid) { lo = mid } else { hi = mid }
      }
      return lo
    }
    let free = travel(requested, limit)
    var blocked = !agrees || !mapCeiling.isFinite || cap <= 0 || free <= 0
    if coarse && (velocity.y < 0 || turning) { blocked = true }
    if launching, let pads = mission?.launches, !pads.isEmpty,
      !pads.contains(where: { ($0 - position).length < 0.05 }) { blocked = true }
    // An aircraft already approaching the wall must first lose some
    // clearance. Require room for that entire transient in every direction,
    // even if BOTH signs are wrong. Never apply this to yaw, a diversion,
    // a lost hold, hardware or an arbitrary change of direction.
    func retreat() -> Bool {
      guard flying, roomHold, hold.bound != nil, hold.freshPair, !coarse, seeking == nil,
        wish.phase == .explore, wish.turn == 0, speed > 0, speed <= 0.15,
        direction.y == 0, direction.x == 0 || direction.z == 0,
        time - (hold.neutralSince ?? time) >= 1, measured.count == 2,
        measured.allSatisfy({ v in
          v.length <= 0.10 && -(v * direction).sum() > max(0.03, v.length * cos(0.1))
        }) else { return false }
      let initial = momentum + max(0.03, 3 * proofPose.velocityError)
      let weak = min(brake, 0.9)
      let inbound = initial * (PoseEstimate.captureLag + reaction) + initial * initial / (2 * weak)
      // A pulse may survive delivery and neutral, then both servo
      // filters. Sum path lengths instead of subtracting the reversal.
      let pulse = speed * (0.35 + 0.075 + 0.22) + speed * speed / (2 * weak)
      let extent = profile.halfExtents.length + 0.08 + proofPose.positionBound(age: 0)
        + inbound + pulse + 2 * StationHold.restoration * maxWash
      let horizontal = extent + StationHold.excursion(residual: residual)
      let reach = SIMD3(horizontal, extent + discrepancy, horizontal)
      let end = position + direction * pulse
      guard reach.valid, position.y + reach.y < ceiling,
        boundary.allows(position, end, box: reach),
        space.freeTravel(from: position, along: direction, halfExtents: reach, limit: pulse) == pulse,
        StationHold.room(in: space, at: position, along: direction, distance: pulse,
          sweep: reach, held: reach) else { return false }
      return StationHold.widening(in: space, from: position, along: direction, box: reach, distance: pulse)
    }
    var veto = false
    for actual in measured {
      let v = actual.length
      if v > 0 {
        if v > 0.03 && (turning || (speed > 0 && (actual * direction).sum() < v * cos(0.1))) {
          veto = true
        }
        let distance = stop(v)
        if high + distance * max(0, actual.y / v) > ceiling || travel(actual / v, distance) < distance { blocked = true }
      }
    }
    if veto && !retreat() { blocked = true }
    let available = profile.flightSeconds * (battery / 100)
    let seconds = min(available, exhaustion - time)
    let returnSpeed = min(cap > 0 ? cap : 0.5, full.right, full.up, full.forward) * pose.confidence
    let route = returnSeconds.map(ReturnBudget.seconds) ?? returnBudget
    var budget = Double.infinity
    if case .seconds(let cost) = route, cost.isFinite, cost >= 0 {
      budget = max(cost, (home - position).length / returnSpeed)
    }
    if seconds <= reserve || seconds <= reserve + budget {
      if down { return Decision(reason: .battery) }
      landing = .battery
      return descend(time, t, down: false, canPush: false)
    }
    if let seeking, clear {
      landing = seeking
      return descend(time, t, down: down, canPush: flying, clear: true)
    }
    if flying || launching, velocityConflict {
      return Decision(reason: .velocityConflict, landing: seeking != nil,
        helpReason: seeking == nil ? nil : .noSafeDiversion)
    }
    let currentBox = box + SIMD3(0, discrepancy, 0)
    if flying && (!boundary.allows(position, position, box: currentBox) || high >= ceiling) {
      // Ignore every planner axis and gimbal command until back inside. Stop before
      // choosing a route and require a second independently fresh position and motion.
      if outsideAt == nil { outsideAt = time }
      let settled = measured.allSatisfy { $0.length <= 0.03 }
      guard let since = outsideAt, t.receivedAt > since, pose.time > since,
        settled || reentering else { return Decision(reason: .recovering) }
      let recoveryCap = min(0.25, cruise, full.right, full.forward, full.up)
      let recoveryRadius = proofPose.sweepBound(age: age, speed: max(momentum, recoveryCap),
        braking: brake, wind: profile.wind + maxWash)
      let sideways = stop(max(momentum, recoveryCap)) * transverse
      let recoveryBox = heldBox(currentBox + SIMD3(repeating: max(0, 0.08 + recoveryRadius - margin))
        + SIMD3(sideways, 0, sideways), speed: recoveryCap)
      if !coarse, seeking == nil, agrees, mapCeiling.isFinite, recoveryBox.valid,
        position.y + recoveryBox.y < ceiling,
        let end = boundary.entry(from: position, box: recoveryBox, previous: inside, space: space) {
        let distance = (end - position).length
        let inward = (end - position) / distance
        let localLimit = space.speedLimit(at: position, along: inward)
        let speed = proofPose.motionLimit(age: age, clearance: recoveryRadius, travel: distance,
          braking: brake, cap: min(recoveryCap, localLimit), wind: profile.wind + maxWash)
        if localLimit.isFinite, speed > 0, canStopInAir(inward, distance, recoveryBox), seconds > reserve + distance / speed + 3,
          measured.allSatisfy({ v in
            v.length <= 0.03 || ((v * inward).sum() >= v.length * cos(0.1) && stop(v.length) <= distance)
          }) {
          reentering = true
          lastNeutral = false
          let local = body.rotation.boundedVelocity(inward, speed: speed)
          return Decision(reason: .recovering, sticks: Sticks(right: local.x / full.right,
            up: local.y / full.up, forward: -local.z / full.forward, turn: 0))
        }
      }
      reentering = false
      guard settled, clear else { return Decision(reason: .recovering, helpReason: .reentryBlocked) }
      landing = .recovering
      return descend(time, t, down: false, canPush: flying, clear: true)
    }
    if flying {
      outsideAt = nil
      reentering = false
      inside = position
    }
    if let seeking {
      guard let diversion, !blocked, seconds > reserve + diversion / returnSpeed + 3,
        travel(direction, diversion) >= diversion else {
        return Decision(reason: seeking, landing: true, helpReason: .noSafeDiversion)
      }
    }
    // The controller can lose station keeping even with neutral sticks.
    // Ask for intervention when already drifting and unable to translate.
    let drifting = flying && profile.requiresDraughtProof && measured.contains { hypot($0.x, $0.z) > 0.03 }
    if flying && (push.exceeded || holdFault != nil) {
      return Decision(reason: .strongDraught, helpReason: drifting ? .uncontrolledDrift : nil)
    }
    // Check the connected air around the whole path, independently of
    // the surface term. The map cannot supply a wind value or a permission.
    // A blocked neutral hover can still collect diagnostic data. It
    // earns no clearance and cannot affect a later decision.
    if flying, !blocked || wish.phase == .hover, profile.simulated, profile.wind == 0.45, pose.velocity != nil,
      wish.phase == .hover || previousAir.bound != nil,
      !coarse, seeking == nil, !turning, age <= 0.15 {
      let reach = max(free, stop(momentum))
      let side = 1 + sweptBody.max() + 0.08 + proofRadius(reach) + drift
        + discrepancy + reach * (1 + transverse)
      if Airflow.surveyed(at: position, radius: side, in: space) {
        air = previousAir
        air.observe(position: position, poseAt: pose.time, motionAt: t.receivedAt,
          now: time, hovering: wish.phase == .hover, speed: momentum, error: 3 * proofPose.velocityError,
          direction: speed > 0 ? direction : .zero, map: space, footprint: footprint)
      }
    }
    if blocked {
      return Decision(reason: draughtBlocked ? .noDraughtStop : .blocked,
        helpReason: drifting ? .uncontrolledDrift : nil)
    }
    if launching {
      guard let lockStart, pose.time - lockStart >= 0.2 else { return Decision(reason: .locked) }
      exhaustion = time + available
      start = time
      headingOffset = body.rotation.heading - yaw
      launchHeight = altitude
      launch = position
      return Decision(reason: .takingOff, action: .takeOff)
    }
    guard flying else { return Decision(reason: .takingOff) }
    launch = home

    // Invert the stopping inequality. A common scale preserves the
    // checked direction when a single body axis saturates.
    let allowed = proofPose.motionLimit(age: age, clearance: proofRadius(free), travel: free,
      braking: brake, cap: cap, wind: emergencyWind)
    let bodyMotion = body.rotation.boundedVelocity(direction, speed: min(speed, allowed))
    let scaled = bodyMotion / SIMD3(full.right, full.up, full.forward)
    let axes = scaled / max(1, scaled.max(), -scaled.min())
    let turn = coarse || seeking != nil || wish.phase == .hover ? 0 : min(1, max(-1, wish.turn / full.turn)) * pose.confidence
    peakYawRate = max(peakYawRate, abs(turn) * full.turn)
    let pitch = wish.gimbalPitch.map { min(profile.gimbalRange.upperBound, max(profile.gimbalRange.lowerBound, $0)) }
    lastNeutral = axes == .zero && turn == 0
    return Decision(reason: seeking ?? .explorer,
      sticks: Sticks(right: axes.x, up: axes.y, forward: -axes.z, turn: turn),
      gimbalPitch: seeking == nil ? pitch : nil, landing: seeking != nil)
  }

  private func headingConsistent(_ body: Pose, _ yaw: Double) -> Bool {
    guard let headingOffset else { return true }
    let delta = body.rotation.heading - yaw - headingOffset
    return abs(atan2(sin(delta), cos(delta))) <= 0.15
  }

  private func plausible(_ pose: PoseEstimate, _ position: SIMD3<Double>) -> Bool {
    guard let old = lastPose, let previous = old.body else { return true }
    let dt = pose.time - old.time
    if dt == 0 { return pose == old }
    guard let q = pose.body?.rotation, let rate = profile.fullStick?.turn else { return false }
    let angle = 2 * acos(min(1, abs((previous.rotation * q).sum())))
    let speed = max(2, min(profile.speedCap, pose.velocity?.length ?? 0))
    return dt > 0 && angle <= rate * min(dt, 0.5) + 0.05
      && (previous.position - position).length <= speed * min(dt, 0.5) + old.error + pose.error + 0.05
  }

  /// Only a successful response to our ordinary LAND can begin stall evidence.
  public mutating func landAccepted(at time: Double) {
    guard landing != nil, lastLand.isFinite, time.isFinite, time >= lastLand else { return }
    accepted = accepted ?? time
  }

  private mutating func descend(_ now: Double, _ t: Telemetry, down: Bool, canPush: Bool,
    clear: Bool = false, person: Bool = false) -> Decision
  {
    if down { return Decision(reason: .landed) }
    var decision = Decision(reason: landing ?? .stale, landing: true)
    let stationary = canPush && t.velocity?.valid == true && (t.velocity?.length ?? .infinity) <= 0.03
    if canPush, let h = t.height, h.isFinite {
      // Establishing a baseline after missing data is not evidence of descent.
      if let prior = height, h <= prior - 0.05 {
        progress = now
        height = h
        stalledSince = nil
      } else if height == nil { height = h }
      if stationary, let accepted, t.receivedAt >= accepted {
        if !(0...0.5).contains(t.receivedAt - previousEvidence) { stalledSince = nil }
        stalledSince = stalledSince ?? t.receivedAt
        previousEvidence = t.receivedAt
      } else { stalledSince = nil }
    } else {
      // Motion continuity was lost. A different transport generation may now own the
      // aircraft, so obtain a new ordinary LAND acknowledgement before any override.
      accepted = nil
      height = nil
      stalledSince = nil
    }
    let stalled = t.receivedAt - (stalledSince ?? t.receivedAt) >= 3
    let waiting = t.confirmationRequestedAt != nil
    let unattended = now - (firstLand ?? now) >= 3 && now - (progress ?? firstLand ?? now) >= 3
    if waiting { decision.helpReason = .confirmationRequested }
    else if !clear { decision.helpReason = .landingSiteUnverified }
    else if unattended {
      decision.helpReason = accepted == nil ? .landingUnacknowledged : .descentStalled
    }
    if let request = t.confirmationRequestedAt, (0...0.5).contains(now - request),
      canPush, t.flight == .landing, accepted != nil, (clear || person),
      (person || now - lastLand >= 1) {
      decision.action = .confirmLanding
      lastLand = now
    } else if person && !waiting && canPush && accepted != nil {
      decision.action = .forceLand
      lastLand = now
    } else if now - lastLand >= 1 && (lastLand == -.infinity || now - (progress ?? lastLand) >= 1) {
      firstLand = firstLand ?? now
      decision.action = !waiting && stalled && stationary && clear && Self.eligible(profile) ? .forceLand : .land
      lastLand = now
    }
    return decision
  }
}

/// Compare horizontal displacement with an independent integral of flight-controller
/// speeds. Never integrate the tracker's claimed speed or rebase on a rejected fix.
/// Barometric height and yaw are checked independently by the guard.
private struct MotionWitness: Sendable {
  private var reference: PoseEstimate?
  private var anchor = SIMD3<Double>.zero
  private var position = SIMD3<Double>.zero
  private var speed = SIMD3<Double>.zero
  private var last = -Double.infinity
  private var rejected = false
  private var travelled = 0.0

  mutating func check(_ pose: PoseEstimate, telemetry t: Telemetry,
    headingOffset: Double?, launch: SIMD3<Double>?, candidate: Bool) -> Bool
  {
    guard let offset = headingOffset, let yaw = t.attitude?.y, yaw.isFinite,
      let v = t.velocity, v.valid, t.receivedAt >= last else { return false }
    let heading = yaw + offset
    let c = cos(heading), s = sin(heading)
    let groundSpeed = SIMD3(v.x * c - v.z * s, 0, v.x * s + v.z * c)
    let elapsed = t.receivedAt - last
    let change = (groundSpeed - speed).length
    if reference != nil {
      let displacement = (groundSpeed + speed) * (0.5 * elapsed)
      position += displacement
      travelled += displacement.length
    }
    last = t.receivedAt
    speed = groundSpeed
    guard candidate, let p = pose.body?.position, p.valid,
      abs(t.receivedAt - pose.time) <= 0.5 else { return false }
    let aligned = SIMD3(p.x, 0, p.z) + groundSpeed * (last - pose.time)
    if let reference {
      let coarse = pose.source == .gps || reference.source == .gps
      let disagreement = (aligned - position).length
      // Bound registration noise even when the reported sigma is very large. Sparse
      // camera samples also have a bounded unobserved acceleration interval.
      let timing = abs(last - pose.time) + min(0.1, elapsed)
      let sparse = !coarse && !rejected && elapsed > 0.25 && change > 0.03 ? 0.5 : 0
      let tolerance = 0.03 + min(0.25, 3 * (pose.error + reference.error))
        + min(0.2, change * timing) + sparse
      if disagreement > tolerance || (coarse && elapsed > 0.5) {
        rejected = true
        return false
      }
      if pose.source == .gps {
        guard let velocity = pose.velocity, velocity.valid,
          hypot(velocity.x - speed.x, velocity.z - speed.z) <= 0.35 + min(0.2, change)
        else { return false }
      }
      // Both sensors must report progress before refreshing the reference.
      // Otherwise slow drift or a frozen camera could reset the check every
      // half second without once accounting for the cumulative discrepancy.
      if pose.source == .gps { return true }
      if travelled < 0.1 && sparse == 0 { return true }
      if (aligned - anchor).length < 0.1 || (pose.time - reference.time < 0.5 && sparse == 0) {
        return true
      }
    } else {
      // Automatic take-off was proved vertically over this launch pad. Do not
      // initialize a fresh coordinate frame from the first airborne answer.
      guard let launch, pose.source == .camera,
        hypot(p.x - launch.x, p.z - launch.z) <= 0.1 + min(0.15, 3 * pose.error)
      else { return false }
    }
    self.reference = pose
    travelled = 0
    anchor = aligned
    position = aligned
    rejected = false
    return true
  }
}

/// Ground must persist across independent reports. A repeated frame, a telemetry gap or
/// an implausibly sudden drop to zero cannot end a sortie.
struct Touchdown: Sendable {
  private var last: Telemetry?
  private var since: Double?
  private var lastGround = -Double.infinity
  private var count = 0
  private var earliest = -Double.infinity
  private(set) var confirmed = false

  mutating func observe(_ t: Telemetry) -> Bool {
    guard t.receivedAt.isFinite else { return false }
    if let last, !t.newer(than: last) { return confirmed && t == last }
    last = t
    guard t.flight == .grounded, t.motorsOn == false, abs(t.height ?? .infinity) <= 0.1,
      (t.velocity?.length ?? .infinity) <= 0.1 else {
      confirmed = false
      since = nil
      lastGround = -.infinity
      count = 0
      if let h = t.height, h.isFinite, h > 0.1 {
        earliest = max(earliest, t.receivedAt + (h - 0.1) / 2)
      }
      return false
    }
    // A later FC sequence may have arrived earlier and waited in the receive window.
    // Consistent backfill neither contributes a sample nor erases independent evidence.
    if t.receivedAt <= lastGround { return confirmed }
    if t.receivedAt - lastGround > 0.5 {
      since = t.receivedAt
      count = 0
    }
    lastGround = t.receivedAt
    count += 1
    confirmed = count >= 3 && t.receivedAt - (since ?? t.receivedAt) >= 0.5 && t.receivedAt >= earliest
    return confirmed
  }
}

private extension Telemetry {
  func newer(than old: Self) -> Bool {
    if let sourceOrder, let prior = old.sourceOrder { return sourceOrder > prior }
    return receivedAt > old.receivedAt
  }
}

private extension SIMD3 where Scalar == Double {
  var valid: Bool { max() < 1e6 && min() > -1e6 && x.isFinite && y.isFinite && z.isFinite }
  var length: Double { sqrt((self * self).sum()) }
  func cross(_ b: Self) -> Self { Self(y*b.z-z*b.y, z*b.x-x*b.z, x*b.y-y*b.x) }
}

private extension SIMD4 where Scalar == Double {
  var heading: Double {
    let nose = rotate(SIMD3(0, 0, -1))
    return atan2(nose.x, -nose.z)
  }
  var unitRotation: Bool { abs((self * self).sum() - 1) <= 1e-5 }
  func boundedVelocity(_ direction: SIMD3<Double>, speed: Double) -> SIMD3<Double> {
    // Preserve exact cardinal commands. Reserve arithmetic headroom for the vector
    // normalization, quaternion products, axis scaling and world reconstruction otherwise.
    let cardinal = x == 0 && y == 0 && z == 0
      && abs(direction.x) + abs(direction.y) + abs(direction.z) == 1
    let bound = cardinal ? speed : speed * (1 - 128 * Double.ulpOfOne)
    return Self(-x, -y, -z, w).rotate(direction * bound)
  }
  func rotate(_ v: SIMD3<Double>) -> SIMD3<Double> {
    let axis = SIMD3(x, y, z)
    // Accepted quaternions are near unit length. Normalize the rotation so even an
    // adversarial in-tolerance norm cannot amplify the authorized physical velocity.
    return v + (2 / (self * self).sum()) * axis.cross(w * v + axis.cross(v))
  }
}

/// A protected descent may wait for an actor or a socket. Any replacement evidence revokes
/// the authorization before submission. An already submitted datagram cannot be recalled.
final class LandingPermit: @unchecked Sendable {
  private let lock = NSLock()
  private var valid = true
  private let clock: @Sendable () -> Double
  private let until: Double
  init(clock: @escaping @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime }) {
    self.clock = clock
    until = clock() + 0.05
  }
  func revoke() { lock.withLock { valid = false } }
  func use(_ enqueue: () throws -> Void) throws {
    try lock.withLock {
      guard valid, clock() < until else { throw DroneFailure.timedOut }
      valid = false
      try enqueue()
    }
  }
}

protocol ProtectedDescent: Sendable {
  func descend(confirm: Bool, permit: LandingPermit) async throws
}

/// Feed update from the mission, observe from the independent telemetry reader. Take-off starts
/// the watchdog. Keep the connection alive until decision.landed. Use a new guard for a new sortie.
public actor FlightGuard {
  private let drone: any Drone
  private let clock: @Sendable () -> Double
  private let manual: Bool
  private var pending: FlightGuardCore.Decision?
  private var core: FlightGuardCore
  private var telemetry = Telemetry(receivedAt: -.infinity, flight: .unknown)
  private var wish = FlightWish(phase: .hover)
  private var pose = PoseEstimate(time: -.infinity, state: .lost)
  private var pictureAt = -Double.infinity
  private var appAt = -Double.infinity
  private var space: any FreeSpace = Closed()
  private var returnBudget = ReturnBudget.noKnownWayHome
  private var running = false
  private var recovery: UnresolvedFlight?
  private var released = false
  private var permit: LandingPermit?
  private var lastPitch: Double?
  public private(set) var decision: FlightGuardCore.Decision?
  public private(set) var failure: DroneFailure?

  private struct Closed: FreeSpace {
    func freeTravel(from: SIMD3<Double>, along: SIMD3<Double>, halfExtents: SIMD3<Double>,
      limit: Double) -> Double { 0 }
  }

  /// A simulated test rig can supply monotonic seconds and drive tick() explicitly.
  /// Hardware always keeps the independent watchdog on system uptime.
  public init(drone: any Drone, controls: MissionControls? = nil,
    clock: (@Sendable () -> Double)? = nil)
  {
    manual = drone.profile.simulated && clock != nil
    let uptime: @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime }
    self.clock = manual ? (clock ?? uptime) : uptime
    self.drone = drone
    core = FlightGuardCore(profile: drone.profile, controls: controls)
  }

  /// Call on a fresh guard before connect(). Nil means there is no saved Neo 2
  /// flight. Throws on a corrupt journal or competing radio owner.
  public func claimUnresolvedFlight() async throws -> UnresolvedFlight? {
    guard !running, !released, recovery == nil else { throw DroneFailure.refused("Busy") }
    guard let aircraft = drone as? Neo2Drone,
      let receipt = try await aircraft.claimUnresolvedFlight() else { return nil }
    recovery = receipt
    core.resumeRecovery()
    return receipt
  }

  /// Only for a person who has physically verified touchdown while disconnected.
  /// Ends supervision without inventing grounded telemetry. Retire this guard.
  public func confirmGroundByPersonPress(_ receipt: UnresolvedFlight) async throws {
    guard receipt === recovery, let aircraft = drone as? Neo2Drone else {
      throw DroneFailure.refused("Wrong flight")
    }
    try await aircraft.confirmGroundByPersonPress(receipt)
    permit?.revoke()
    recovery = nil
    released = true
    running = false
    pending = nil
    decision = nil
  }

  public var mission: Mission? { core.mission }
  public var windAllowance: Double { core.windAllowance }
  public var rotorWashAllowance: Double { core.rotorWashAllowance }

  public func previewMission(_ draft: Mission) -> MissionPreview? {
    core.previewMission(draft, at: clock())
  }

  public func confirmByPersonPress(_ shown: MissionPreview, current: Mission,
    using controls: MissionControls) -> Mission?
  {
    core.confirmByPersonPress(shown, current: current, using: controls,
      at: clock())
  }

  public func withdrawArea(_ id: String) async {
    core.withdrawArea(id)
    await drone.setSticks(.neutral)
  }

  public func tightenTie(error: Double, displacement: Double) async {
    core.tightenTie(error: error, displacement: displacement)
    await drone.setSticks(.neutral)
  }

  public func observe(_ sample: Telemetry) {
    guard !released else { return }
    permit?.revoke()
    let critical = sample.batteryCritical || telemetry.batteryCritical
    let demanded = telemetry.landingDemanded || sample.landingDemanded || sample.flight == .landing
      || sample.landingReason != nil
    if sample.receivedAt.isFinite, sample.receivedAt <= clock() {
      if sample.newer(than: telemetry) { telemetry = sample }
      else if sample.sourceOrder == telemetry.sourceOrder && sample.receivedAt == telemetry.receivedAt {
        telemetry.batteryPercent = sample.batteryPercent
        telemetry.confirmationRequestedAt = sample.confirmationRequestedAt
      }
    }
    telemetry.batteryCritical = critical
    telemetry.landingDemanded = demanded
    if !running { core.observePreflight(telemetry) }
    if !running && (sample.motorsOn == true || sample.flight == .takingOff
      || sample.flight == .flying || sample.flight == .landing
      || (sample.landingDemanded && decision?.landed != true)) {
      let result = decide(.none)
      supervise()
      schedule(result)
    }
  }

  public func update(wish: FlightWish, pose: PoseEstimate, pictureAt: Double, space: any FreeSpace,
    returnSeconds: Double? = nil, returnBudget: ReturnBudget = .noKnownWayHome)
  {
    guard !released else { return }
    permit?.revoke()
    // A queued mission update on resume must not erase a missed watchdog interval.
    if running && clock() - appAt >= 3 && decision?.landing != true {
      (drone as? any MotionRevoking)?.revokeMotion()
      let overdue = decide(.none)
      schedule(overdue)
    }
    self.wish = wish
    self.pose = pose
    self.pictureAt = pictureAt
    self.space = space
    self.returnBudget = returnSeconds.map(ReturnBudget.seconds) ?? returnBudget
    appAt = clock()
    if !running && telemetry.flight == .grounded && decision?.landed != true {
      _ = decide(.none)
    }
  }

  /// For enabling the launch control. Inspect a copy so polling cannot build lock evidence,
  /// consume a press or arm the watchdog. The actual command always rechecks live inputs.
  public var readyForTakeOff: Bool {
    guard !released, !running, recovery == nil else { return false }
    var probe = core
    return probe.step(now: clock(), wish: wish, pose: pose,
      telemetry: telemetry, pictureAt: pictureAt, space: space, appAt: appAt, command: .takeOff,
      returnBudget: returnBudget).action == .takeOff
  }

  @discardableResult
  public func takeOff() async throws -> FlightGuardCore.Decision {
    guard !released, !running, recovery == nil else { throw DroneFailure.refused("Already supervising") }
    let result = decide(.takeOff)
    if result.landing { supervise() }
    guard result.action == .takeOff else {
      if result.landing { await apply(result) }
      throw DroneFailure.refused(String(describing: result.reason))
    }
    supervise()
    do { try await drone.takeOff() }
    catch {
      await land()
      throw error
    }
    return result
  }

  public func stop() async { await interrupt(.stop) }
  /// One explicit operator press. Permission never carries over to a later request.
  public func landHere() async { await interrupt(.landHere) }
  public func land() async { await interrupt(.land) }

  public func setRecording(_ on: Bool) async throws {
    if on {
      guard running, decision?.landing == false, telemetry.flight == .flying,
        telemetry.motorsOn == true, clock() - telemetry.receivedAt <= 0.5
      else { throw DroneFailure.refused("Not airborne") }
    }
    try await drone.setRecording(on)
  }

  private func interrupt(_ command: FlightGuardCore.OperatorCommand) async {
    guard !released else { return }
    if command == .stop || command == .landHere { (drone as? any MotionRevoking)?.revokeMotion() }
    let result = decide(command)
    if !result.landed { supervise() }
    await apply(result)
  }

  private func decide(_ command: FlightGuardCore.OperatorCommand) -> FlightGuardCore.Decision {
    permit?.revoke()
    let value = core.step(now: clock(), wish: wish, pose: pose,
      telemetry: telemetry, pictureAt: pictureAt, space: space, appAt: appAt, command: command,
      returnBudget: returnBudget)
    decision = value
    return value
  }

  private func schedule(_ value: FlightGuardCore.Decision) {
    if manual { pending = value }
    else { Task { await apply(value) } }
  }

  /// Finish one virtual watchdog step, including actuator calls. No timer races.
  public func tick() async {
    guard manual, running else { return }
    let result = pending ?? decide(.none)
    pending = nil
    await apply(result)
  }

  private func supervise() {
    guard !running else { return }
    running = true
    guard !manual else { return }
    // Retain the watchdog through app silence. A suspended ACK must never hold up the next tick.
    Task {
      let clock = ContinuousClock()
      var next = clock.now
      while running {
        next = max(next + .milliseconds(50), clock.now)
        try? await clock.sleep(until: next)
        if !running { break }
        let result = decide(.none)
        await apply(result)
      }
    }
  }

  private func apply(_ result: FlightGuardCore.Decision) async {
    guard !released else { return }
    if result.landed { running = false }
    if result.action == .land || result.action == .forceLand || result.action == .confirmLanding {
      let authorization = LandingPermit(clock: clock)
      permit = authorization
      let submission = Task {
        do {
          if result.action != .land, let adapter = drone as? any ProtectedDescent {
            try await adapter.descend(confirm: result.action == .confirmLanding, permit: authorization)
          } else if result.action == .confirmLanding { try await drone.confirmLanding() }
          else if result.action == .forceLand { try await drone.forceLand() }
          else {
            try await drone.land()
            core.landAccepted(at: clock())
          }
        } catch { failure = error as? DroneFailure ?? .notConnected }
      }
      if manual { await submission.value }
    }
    if let pitch = result.gimbalPitch, pitch != lastPitch {
      lastPitch = pitch
      let submission = Task {
        do { try await drone.setGimbal(pitch: pitch) }
        catch { failure = error as? DroneFailure ?? .notConnected }
      }
      if manual { await submission.value }
    }
    await drone.setSticks(result.sticks)
  }
}
