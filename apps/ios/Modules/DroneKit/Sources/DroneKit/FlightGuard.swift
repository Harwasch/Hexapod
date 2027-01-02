import Foundation

/// One instance per sortie. Drive this directly on a virtual clock, or use FlightGuard on the phone.
/// Only the person's slide supplies .takeOff. Neither new wishes nor recovered links clear a landing.
public struct FlightGuardCore: Sendable {
  /// Optional fresh candidate from the explorer. Points end directly above
  /// launch. Costs include manoeuvres and inspection, excluding hard reserve.
  /// The guard verifies every segment again and can only increase these costs.
  public struct HomeRoute: Sendable {
    public let time, travelSeconds, landingSeconds: Double
    public let points: [SIMD3<Double>]
    public init(time: Double, points: [SIMD3<Double>], travelSeconds: Double, landingSeconds: Double) {
      self.time = time
      self.points = points
      self.travelSeconds = travelSeconds
      self.landingSeconds = landingSeconds
    }
  }

  public enum PadPicture: Sendable { case notConnected, required }
  /// groundClear: a person sees that the ground below is clear. It lands here
  /// like a proved pad, for this one descent, and is never force.
  public enum OperatorCommand: Sendable { case none, takeOff, stop, land, landHere, groundClear }
  public enum Action: Sendable { case none, takeOff, land, confirmLanding, forceLand }
  public enum Reason: Sendable {
    case stopped, operatorLand, aircraft, silent, stale, blocked, battery, locked, noWayHome
    case grounded, takingOff, takeOffTimeout, explorer, landed, recovering
  }
  /// Why the pilot needs help now, independent of what initiated the landing.
  public enum HelpReason: Sendable, Equatable {
    case landingSiteUnverified, noSafeDiversion, reentryBlocked, noWayHome
    case landingUnacknowledged, descentStalled, confirmationRequested
    /// Something was seen below. The guard does not come down on it.
    case somethingBelow
  }
  public struct Decision: Sendable, Equatable {
    public let reason: Reason
    public fileprivate(set) var sticks: Sticks = .neutral
    public fileprivate(set) var action: Action = .none
    public fileprivate(set) var gimbalPitch: Double?
    public fileprivate(set) var landing = false
    public fileprivate(set) var helpReason: HelpReason?
    /// Compatibility runs cannot earn pad-picture bench credit.
    public fileprivate(set) var mapOnly = false
    public fileprivate(set) var carriedProof = false
    public fileprivate(set) var driftEmergency = false
    /// A landing command has gone out in this flight, from this tick on.
    public fileprivate(set) var landSent = false
    /// A person had approved the place of the latest one.
    public fileprivate(set) var landApproved = false
    /// The ground below rests on a person's word, not on a proof.
    public fileprivate(set) var personClear = false
    public var needsHelp: Bool { helpReason != nil }
    /// Credit for an ordinary simulated landing request with picture
    /// evidence. A request alone is never proof of touchdown.
    public var verifiedLanding: Bool { action == .land && !mapOnly && !personClear && helpReason == nil }
    public var landed: Bool { reason == .landed && !landing }
  }

  public static let requiredProof: Set<String> = [
    "open-air", "gps", "slope", "wires", "sections",
    "link", "land", "link-loss", "lens", "sticks", "ring", "files", "track", "room",
    "hold-time", "land-start", "land-speed", "land-stop", "place", "draught",
    "airflow", "outline", "transition", "spin-match",
  ]
  /// Assumed until measured: the longest an aircraft takes to show that it
  /// follows a LAND (s), and the slowest it then comes down (m/s).
  static let landStart = 1.5
  static let landSpeed = 0.25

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
    return [s.right, s.up, s.forward, s.turn, brake, rise, s.takeOffSeconds ?? 1].allSatisfy { $0.isFinite && $0 > 0 }
  }

  public let profile: DroneProfile
  public let padPicture: PadPicture
  private var looks = PadLooks()
  private var inspectionPitch: Double?
  private var lookDistance: Double?
  private var padWait: PadWait?
  private var waiting = false
  private var lastPitch: Double?
  private var descentProof: DescentProof?
  private var canConfirm = false
  private var boundary: MissionGuard
  private var inside: SIMD3<Double>?
  private var outsideAt: Double?
  private var reentering = false
  private var touchdown = Touchdown()
  private var lastTime = -Double.infinity
  private var lastMotion: Telemetry?
  private var lastPicture = -Double.infinity
  private var lastMark: (mark: UInt64, time: Double)?
  private var lastPose: PoseEstimate?
  private var visualProof: (time: Double, map: any FreeSpace)?
  private var witness = MotionWitness()
  private var cameraTravel = CameraTravel()
  private var needsVisualLock = false
  private var visualSince: Double?
  private var bias = BiasWatch()
  private var doubtBias = BiasWatch()
  private var lastDoubt = -Double.infinity
  private var launchError = 0.0
  private let readings: ReadingBounds
  private var headingOffset: Double?
  private var reacquiring: Double?
  private var lockStart: Double?
  private var lockSample: PoseEstimate?
  private var launch: SIMD3<Double>?
  private var launchHeight = 0.0
  private var start: Double?
  private var airborne = false
  private var unsafeSince: Double?
  private var lostSince: Double?
  private var holdProof: HoldProof?
  private var cameraInterrupted = false
  private var firstFix: Double?
  private var lastFix: Double?
  private var firstMotion: Double?
  private var lastLoss = -Double.infinity
  private var wander = ProvedDrift()
  private var hoverAt: SIMD3<Double>?
  private var flown = FlownAir()
  private var places = PlaceWitness()
  private var placeScan = PlaceScan()
  private var scanPitch: Double?
  /// What the last place proofs leave open. Charged like blind steering.
  private var placeLimit = 0.0
  private var slowSum = SlowSum()
  private var standAt: SIMD3<Double>?
  private var quietFrom = -Double.infinity
  private var offSince: Double?
  private var tight: (time: Double, off: Double, place: SIMD3<Double>)?
  /// No way down fits any more. Since when it fits again, and whether this
  /// alone made the emergency or the landing.
  private var noRoom = false
  private var roomSince: Double?
  private var roomEmergency = false
  private var roomLanding = false
  /// Since when everything is proved again under a landing that only a doubt
  /// asked for, and how long that must last. Each release doubles it.
  private var provedSince: Double?
  private var provedFor = 3.0
  /// The battery or the aircraft asked. That alone overrides what is below.
  private var mustLand = false
  /// Something is below and the steering will not last: on the way to a spot.
  private var leaving = false
  /// Where something was last seen below. Seeing nothing there later is no proof.
  private var below: SIMD3<Double>?
  /// Drift the controller itself reported lately, in the camera's frame.
  private var seenDrift = SeenDrift()
  private var blind = BlindSteering()
  private var blindSpeed = SIMD3<Double>.zero
  /// Commanded travel, now and since the hover place was set.
  private var planned = SIMD3<Double>.zero
  private var journey = SIMD3<Double>.zero
  static let blindLimit = 0.5
  private var leaning = false
  private var leant = false
  /// Ground a refused return lost to the wind.
  private var lostGround = SIMD3<Double>.zero
  private var returnPlace: SIMD3<Double>?
  private var place: SIMD3<Double>?
  /// The climb went further sideways than the stated steady draught explains.
  private var overdrawn = false
  /// The first time it was in the hover after the automatic take-off.
  private var hovered: (time: Double, height: Double)?
  /// Where that hover began. After a low one, since when it climbs to the
  /// working height. Then that the draught is checked and it may fly.
  private var low: (time: Double, place: SIMD3<Double>, error: Double)?
  private var rising: Double?
  private var checked = false
  var blindCharge: Double { blind.most }
  func placeSure(at time: Double) -> Bool { places.confirms(at: time) }
  /// For the attacks: what is charged, and what the two checks believe.
  private(set) var auditUnseen = 0.0
  var auditDrift: SIMD3<Double> { wander.drift }
  var auditLeap: Bool { witness.leap != nil }
  private var climbs = PadClimbs()
  private var lastCommandSpeed = 0.0
  // A safety demand survives recovery and later Stop presses. It permits only ordinary LAND.
  private var emergency = false
  private var driftEmergency = false
  private var driftWatch = NetMotion()
  private var outage = CameraOutage()
  private var currentClear = false
  private var personClear: PersonClear?
  private var vouched = false
  private var landSent = false
  private var landApproved = false
  private var exhaustion = Double.infinity
  private var climbTo: Double?
  private var look: (time: Double, origin: SIMD3<Double>, side: SIMD3<Double>)?
  private var returnOnly = false
  private var seeking: Reason?
  private var landing: Reason?
  private var firstLand: Double?
  private var lastLand = -Double.infinity
  private var stalledSince: Double?
  private var height: Double?
  private var accepted: Double?
  private var previousEvidence = -Double.infinity
  private var progress: Double?

  public init(profile: DroneProfile, controls: MissionControls? = nil,
    padPicture: PadPicture = .notConnected) {
    self.init(profile: profile, controls: controls, readings: ReadingBounds(), padPicture: padPicture)
  }

  // Explicit sensor calibration for synchronous, noise-free simulation rigs.
  init(profile: DroneProfile, controls: MissionControls?, readings: ReadingBounds,
    padPicture: PadPicture = .notConnected) {
    self.padPicture = profile.simulated ? padPicture : .required
    self.profile = profile
    self.readings = profile.simulated ? readings : ReadingBounds()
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
    command: OperatorCommand = .none, returnSeconds: Double? = nil, returnBudget: ReturnBudget = .noKnownWayHome,
    landingView: LandingView? = nil, homeRoute: HomeRoute? = nil, pictureMark: UInt64? = nil) -> Decision
  {
    inspectionPitch = nil
    lookDistance = nil
    leant = leaning
    leaning = false
    if now.isFinite {
      let dt = max(0, min(0.5, now - lastTime))
      blind.add(seenDrift.pay(blindSpeed * dt))
      blind.mark(now)
      if let held = hoverAt {
        // A commanded step takes the place along. Only a journey ends it, so
        // many small steps cannot hide what the air does in between.
        (hoverAt, journey) = (held + planned * dt, journey + planned * dt)
        if journey.length > Self.blindLimit { hoverAt = nil }
      }
      if hoverAt == nil { journey = .zero }
      wander.braking = profile.fullStick?.braking ?? 0
      wander.steered(dt)
    }
    blindSpeed = .zero
    planned = .zero
    // The same pixels under a new time are no new picture. Nil is unknown.
    var pictureAt = pictureAt
    if profile.simulated, let pictureMark {
      if let old = lastMark, old.mark == pictureMark { pictureAt = min(pictureAt, old.time) }
      else { lastMark = (pictureMark, pictureAt) }
    }
    var result = decide(now: now, wish: wish, pose: pose, telemetry: t, pictureAt: pictureAt,
      space: space, appAt: appAt, command: command, returnSeconds: returnSeconds,
      returnBudget: returnBudget, landingView: landingView, homeRoute: homeRoute)
    if profile.simulated, start != nil, !emergency, !cameraInterrupted,
      failedHold(result, now: now, telemetry: t, space: space) || failedReturn(result, wish: wish) {
      noRoom = true
    }
    if profile.simulated, start != nil, !emergency, !cameraInterrupted, noRoom, below == nil {
      driftEmergency = true
      emergency = true
      landing = landing ?? .blocked
      result = descend(now, t, down: false, canPush: true, clear: currentClear)
    }
    result.driftEmergency = driftEmergency
    if below != nil, noRoom || (result.landing
      && [.landingSiteUnverified, .confirmationRequested].contains(result.helpReason)) {
      result.helpReason = .somethingBelow
    }
    // Every tick that asks the aircraft to stand still has a place, whoever
    // asked and whatever the wish is called: a hover, a turn, a veto or a wait.
    if profile.simulated, let place = standAt, result.action == .none,
      result.sticks.right == 0, result.sticks.forward == 0 {
      // Braking is over at 0.1 m/s, or once it had its time if a wind is faster.
      if hoverAt == nil, (pose.velocity ?? t.velocity)?.length ?? .infinity <= 0.1 || now >= quietFrom {
        hoverAt = place
        seenDrift = SeenDrift()
      }
    }
    if let full = profile.fullStick {
      lastCommandSpeed = SIMD3(result.sticks.right * full.right, result.sticks.up * full.up,
        result.sticks.forward * full.forward).length
      // Leaning back is no planned travel. Losing ground anyway stays visible.
      if (result.sticks.right != 0 || result.sticks.forward != 0) && !leaning {
        quietFrom = now + 0.35 + lastCommandSpeed / (full.braking ?? .infinity)
      }
      let body = SIMD3(result.sticks.right * full.right, 0, -result.sticks.forward * full.forward)
      wander.command = pose.body.map { $0.rotation.rotate(body) } ?? .zero
      wander.leaning = leaning
      // The short step aside for a pad look comes back to the same place.
      if !leaning, lookDistance == nil { planned = SIMD3(wander.command.x, 0, wander.command.z) }
      if lastCommandSpeed > (holdProof?.command ?? 0) { holdProof?.command = lastCommandSpeed }
    }
    result.mapOnly = padPicture == .notConnected
    if profile.simulated && start != nil {
      // A nil pitch leaves the last command running on the aircraft.
      if inspectionPitch == nil { result.gimbalPitch = 0 }
      else if result.gimbalPitch == nil && looks.started != nil { result.gimbalPitch = 0 }
      // The wait has one view, whatever the wish or the branch says.
      if waiting, result.action == .none { result.gimbalPitch = inspectionPitch ?? 0 }
      if let pitch = result.gimbalPitch { result.gimbalPitch = max(pitch, tiltFloor) }
      if let scanPitch, !waiting, result.action == .none { result.gimbalPitch = scanPitch }
      if result.action == .land, firstLand == now, result.helpReason == nil,
        padPicture == .required, let view = landingView, let p = pose.body?.position,
        (0...1.5).contains(p.y - view.surface.centre.y) {
        descentProof = DescentProof(view: view, last: view.time)
      }
    }
    switch result.action {
    case .land, .forceLand, .confirmLanding:
      landSent = true
      landApproved = vouched || command == .landHere
    case .none, .takeOff: break
    }
    if let pitch = result.gimbalPitch { lastPitch = pitch }
    result.landSent = landSent
    result.landApproved = landApproved
    return result
  }

  /// The steady draught that a start allows for. The room confirmed at the
  /// start holds it from lift-off to the ground again, without gusts. With the
  /// simulator's gusts on top that room holds 1 cm/s, and 6 cm/s where the
  /// take-off can stop low. Not measured yet.
  static let draught = 0.12
  /// Sideways room for the draught that a start with a low hover asks for, the
  /// same as for a climb to the working height in one piece.
  static let startRoom = 1.04
  /// Where a start with a low hover climbs to by itself.
  static let workHeight = 1.2
  /// Its take-off can stop low: measured, never assumed of a real aircraft.
  private var lowStart: Bool {
    profile.takeOffStop != nil && (profile.simulated || profile.proven.contains("take-off-stop"))
  }
  /// How long a take-off may last before it counts as failed.
  static let liftSeconds = 8.0
  /// After a loss the camera stays level until the place has been held for a
  /// second without a break. Then it tilts at 8° a second: the tracker calls
  /// under 0.15 rad/s steady. Before the first loss there is no limit.
  static let firmSeconds = 1.0, tiltRate = 0.14
  private var tiltFloor: Double {
    guard lastLoss.isFinite else { return -.infinity }
    guard let firstFix, let lastFix else { return 0 }
    return -Self.tiltRate * max(0, lastFix - firstFix - Self.firmSeconds)
  }

  private mutating func decide(now: Double, wish: FlightWish, pose: PoseEstimate,
    telemetry t: Telemetry, pictureAt: Double, space: any FreeSpace, appAt: Double,
    command: OperatorCommand, returnSeconds: Double?, returnBudget: ReturnBudget,
    landingView: LandingView?, homeRoute: HomeRoute?) -> Decision
  {
    let clockOK = now.isFinite && now >= 0 && now >= lastTime
    let time = clockOK ? now : max(0, lastTime)
    lastTime = time
    func fresh(_ value: Double, _ age: Double = 0.5) -> Bool {
      clockOK && value >= 0 && value <= time && time - value <= age
    }
    let priorMotion = lastMotion
    let priorPose = lastPose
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
    let radioAge = time - t.receivedAt + readings.latency
    let fixAge = time - pose.time
    let coarse = pose.source == .gps
    let sourceOK = coarse ? (flying && visualProof != nil && pose.velocity?.valid == true)
      : pose.time <= pictureAt
    let heading = pose.body.map { $0.rotation.heading } ?? .nan
    let yaw = t.attitude?.y ?? .nan
    let offset = headingOffset ?? (heading - yaw)
    let delta = heading - yaw - offset
    let yawResidual = atan2(sin(delta), cos(delta))
    // The FC reports height above takeoff. Motors-off ground fixes the
    // physical origin at zero even if the launch packet read +/- one count.
    let heightResidual = (pose.body?.position.y ?? .nan) - (launch?.y ?? 0) - (t.height ?? .nan)
    let verticalError = launchError + pose.positionBound(age: 0) + readings.heightError
      + readings.climbLimit(profile) * (radioAge + fixAge)
    let yawError = 2 * readings.angleError + (profile.fullStick?.turn ?? 0) * (radioAge + fixAge)
    let packet = t.velocity.flatMap { v in
      v.valid && yaw.isFinite ? PacketSpeed(v, yaw: yaw, bounds: readings,
        growth: readings.change(radioAge, profile)) : nil
    }
    let visual = pose.velocity?.yawed(-offset)
    let speedError = 3 * pose.velocityError + readings.change(fixAge, profile)
      + 2 * hypot(visual?.x ?? 0, visual?.z ?? 0) * sin(readings.angleError / 2)
    // Overlap keeps the position available. Movement also needs the
    // joined guard's tighter launch-relative height and heading checks.
    // Two rounded height endpoints already fit the 10 cm base budget.
    // A less certain fix explains more: 6 cm of controller height plus three
    // sigma now and at launch. With both at 1 cm that is the joined 12 cm.
    // The vertical sweep pays the whole difference in either case.
    let heightLimit = max(0.1 + min(0.1, 2 * pose.error),
      min(0.25, 0.06 + launchError + 3 * pose.error - 1e-9))
    let heightGap = launch == nil ? 0 : abs(heightResidual + launchHeight)
    let permitsMotion = launch == nil || (heightGap
      <= heightLimit && abs(yawResidual) <= 0.15)
    // The bias alarm grants a steady gap the same room, and never less than
    // the joined guard's 20 cm: every centimetre is charged meanwhile. The
    // controller counts height in 10 cm steps, so growth inside that room
    // cannot be told from a count. A growing gap leaves it: motion stops at
    // the limit, and past both the position is given up.
    let heightExcess: Double = {
      let x = heightResidual + launchHeight, room = max(0.2, heightLimit)
      let wide = x - max(-room, min(room, x))
      let raw = heightResidual - max(-readings.heightError, min(readings.heightError, heightResidual))
      return abs(wide) < abs(raw) ? wide : raw
    }()
    let agree = launch == nil || (abs(heightResidual) <= verticalError
      && abs(yawResidual) <= yawError
      && (visual.map { packet?.overlaps($0, radius: speedError) == true } ?? true))
    var localized = agree && yaw.isFinite && t.height?.isFinite == true
    let candidate = localized && fresh(pose.time) && fresh(pictureAt) && sourceOK
      && pictureAt >= lastPicture && pose.usableLock && pose.velocity?.valid != false
      && pose.body.map { plausible(pose, $0.position) } == true
    let travelOK = !flying || (candidate && cameraTravel.check(pose))
    if flying, hovered == nil { hovered = (time, t.height ?? .infinity) }
    if start != nil, hovered == nil, !down, motion, !coarse {
      witness.climb(at: t.receivedAt, packet: packet, offset: headingOffset, readings: readings)
    }
    // Proofs of the place from nothing but one picture each. Enough of them
    // set the witness a new reference, and blind steering shrinks to what
    // they leave open. Its tolerance stays as it is.
    if flying, !coarse, profile.simulated || profile.proven.contains("place") {
      if candidate, travelOK, let p = pose.body?.position {
        places.fly(pose.time, p, bound: pose.positionBound(age: 0), yaw: yaw, pitch: t.gimbalPitch)
        // A camera that leapt may have gone to a twin of the place, and then
        // every proof from that place repeats the error. So a leap stays
        // charged in full for the flight, whatever confirms it.
        if let proof = pose.place, let limit = places.add(proof, now: time),
          witness.leap.map({ proof.pictureTime >= $0.time
            && blind.most(adding: -$0.gap) < Self.blindLimit }) != false {
          if let leap = witness.leap {
            blind.keep(-leap.gap)
            hoverAt = nil
            below = below.map { $0 + leap.gap }
          }
          witness.renew(from: proof.pictureTime)
          blind.cover(limit, until: proof.pictureTime)
          placeLimit = limit
        }
      } else { places.lost() }
      // Refusing proofs that nobody repeats cost their distance, no flight.
      if let gap = places.against, places.silent(at: time),
        max(blind.most(adding: [gap, 0, gap]), blind.most(adding: [-gap, 0, -gap])) < Self.blindLimit {
        blind.add([gap, 0, gap])
        blind.add([-gap, 0, -gap])
        places.forgive()
      }
    }
    let consistent = flying
      ? witness.check(pose, at: t.receivedAt, packet: packet, offset: headingOffset,
        launch: launch, candidate: candidate, readings: readings, profile: profile) && travelOK
      : pose.body.map { plausible(pose, $0.position) } == true
    // The camera and the controller tell different drifts of the climb.
    if flying, let gap = witness.started {
      let worst = gap / 2.0.squareRoot()
      blind.keep([worst, 0, worst])
      blind.keep([-worst, 0, -worst])
    }
    if flying, let far = witness.carried, let start,
      far > Self.draught * (time - start) + 0.1 + min(0.15, 3 * pose.error) { overdrawn = true }
    // A leap is no drift, and no air flown through. The wind from before it
    // still blows.
    if flying, witness.leapt {
      wander.shift(witness.jump)
      flown = FlownAir()
    }
    if flying, let gap = witness.owed {
      blind.keep(-gap)
      hoverAt = nil
      below = below.map { $0 + gap }
    }
    // Camera and controller went on together for five seconds after one miss.
    // Start the check over, and charge the whole miss on every side like blind
    // steering. That budget lasts the flight, so a slide cannot repeat this.
    if flying, !coarse, candidate, travelOK, !consistent, let gap = witness.settled,
      blind.most(adding: -(witness.leap?.gap ?? gap)) < Self.blindLimit {
      // The aircraft may be that much behind the camera.
      if let leap = witness.leap { blind.keep(-leap.gap) } else { blind.add(-gap) }
      witness.restart(pose)
      // The old place was kept in the old frame.
      hoverAt = nil
      below = below.map { $0 + gap }
    }
    // Evaluate the independent position witness even while the bias
    // alarm is active. Otherwise the alarm would block its own recovery.
    if flying && !coarse && candidate && consistent, let packet {
      func excess(_ x: Double, _ radius: Double) -> Double {
        x - max(-radius, min(radius, x))
      }
      localized = bias.accepts(motion: t.receivedAt, fix: pose.time,
        height: heightExcess,
        yaw: excess(yawResidual, 2 * readings.angleError),
        velocity: visual.map(packet.residual),
        skew: readings.pairSkew(motion: t.receivedAt, fix: pose.time))
    } else if !bias.unproved() && flying {
      localized = false
    }
    let acceptedPose = candidate && consistent && localized && places.against == nil
    // Honest rounding and sway can trip the position witness for minutes.
    // The camera still agrees with itself and with every single packet.
    // That buys no motion and no pad proof, only a hold that pays the miss.
    var doubt: Double?
    if acceptedPose { doubtBias = BiasWatch() }
    else if flying, !coarse, candidate, travelOK, localized, !witness.still,
      let miss = witness.miss ?? places.against.map({ (distance: min(0.5, $0), seconds: .infinity) }),
      let packet, let visual {
      func excess(_ x: Double, _ radius: Double) -> Double { x - max(-radius, min(radius, x)) }
      if doubtBias.accepts(motion: t.receivedAt, fix: pose.time,
        height: heightExcess,
        yaw: excess(yawResidual, 2 * readings.angleError), velocity: packet.residual(visual),
        skew: readings.pairSkew(motion: t.receivedAt, fix: pose.time)) {
        // The miss may be a real drift that goes on through the wait and descent.
        let ahead = CameraOutage.graceSeconds + max(0, t.height ?? 0) / Self.landSpeed + Self.landStart
        doubt = miss.distance * (1 + ahead / miss.seconds)
      }
    }
    if coarse { needsVisualLock = true }
    if needsVisualLock {
      if !coarse && acceptedPose && permitsMotion {
        visualSince = visualSince ?? pose.time
        if pose.time - (visualSince ?? pose.time) >= 0.2 { needsVisualLock = false }
      } else { visualSince = nil }
    }
    // Never spend camera clearance on a dead controller. A height disagreement
    // with a live controller is loss of localization, including during climb.
    let live = motion && t.velocity?.valid == true && t.attitude?.valid == true
      && t.height?.isFinite == true && t.gimbalPitch?.isFinite != false
      && (0...100).contains(t.batteryPercent ?? -.infinity)
    let cameraFlight = profile.simulated && start != nil && !down && !coarse
    if cameraFlight {
      // A height veto stops motion, but the position itself is still proved.
      if !acceptedPose || (cameraInterrupted && !live) {
        cameraInterrupted = true
        lastLoss = time
        firstFix = nil
        lastFix = nil
      } else if live {
        // A height veto leaves the place proved. A turned heading does not.
        if pose.time - (lastFix ?? pose.time) > 0.5
          || (launch != nil && abs(yawResidual) > 0.15) { firstFix = nil }
        if firstFix == nil || !permitsMotion { firstMotion = nil }
        firstFix = firstFix ?? pose.time
        lastFix = pose.time
        if permitsMotion { firstMotion = firstMotion ?? pose.time }
        if pose.time - (firstMotion ?? pose.time) >= 0.5 { cameraInterrupted = false }
      }
    }
    let placed = acceptedPose && !(cameraFlight && cameraInterrupted)
    let tracked = placed && permitsMotion
    place = tracked && flying ? pose.body?.position : nil
    // Nobody steers between the pad and this check, so the aircraft drifts as
    // the air does. Only a drift that is surely inside the limit lets it go
    // on. What cannot be told in time counts as too strong.
    var wish = wish
    if flying, !coarse, !checked, landing == nil, let hovered, let start, let launch {
      let stopped = lowStart && hovered.height < 0.8
      if let since = rising {
        checked = (t.height ?? 0) >= Self.workHeight - 0.05 || time - since > 4
        if !checked { wish = .init(phase: .explore, velocity: [0, 0.6, 0]) }
      } else if tracked, let p = pose.body?.position {
        let error = pose.positionBound(age: 0), from = low ?? (pose.time, p, error)
        low = from
        func pace(_ q: SIMD3<Double>, _ then: Double, _ e: Double) -> (least: Double, most: Double) {
          let d = hypot(p.x - q.x, p.z - q.z), dt = max(0.01, pose.time - then)
          return ((d - e - error) / dt, (d + e + error) / dt)
        }
        let all = pace(launch, start, launchError + (witness.started ?? 0))
        let here = stopped ? pace(from.place, from.time, from.error) : all
        if max(all.least, here.least) > Self.draught { overdrawn = true }
        else if !stopped || pose.time - from.time >= 1, max(all.most, here.most) <= Self.draught {
          if stopped { rising = time } else { checked = true }
        }
      }
      if !checked, rising == nil, time - hovered.time > (stopped && low != nil ? 3 : 1) { overdrawn = true }
    }
    // Keep proving the hold under a height veto. Charge the disagreement on
    // every side, so one later lost frame does not start from an old proof.
    // A leap counts from its first moment, refused or not.
    let unseen = max(blind.most(adding: -(witness.leap?.gap ?? .zero)), placeLimit)
    auditUnseen = unseen
    // Proofs need another view. Ask for one before the charge runs out.
    let scan = profile.simulated && places.offered && flying && !coarse && candidate && !emergency
      && (!acceptedPose || leant || blind.most > placeLimit + 0.1 || slowSum.speed != .zero)
    scanPitch = placeScan.pitch(at: time, wanted: scan, answered: places.confirms(at: time), rate: Self.tiltRate)
    let bound = pose.positionBound(age: 0) + unseen
      + (permitsMotion ? 0 : abs(heightResidual))
    // Between flickers a short stable stretch re-proves the place only if it
    // is tighter than the hold it replaces, and lies inside that hold.
    let reproved = acceptedPose && cameraInterrupted && live
      && pose.time - (firstFix ?? pose.time) >= 0.2
      && holdProof?.contains(pose, bound: bound, now: time, profile: profile) != false
    func hold(at p: SIMD3<Double>, error: Double, side: Double = 0) -> HoldProof {
      HoldProof(time: pose.time, height: t.height ?? 0, position: p, error: error,
        speed: (pose.velocity?.length ?? 0) + 3 * max(0.01, pose.velocityError),
        command: lastCommandSpeed, gap: permitsMotion ? heightGap : 0, side: side,
        map: space, boundary: boundary)
    }
    if cameraFlight, live, flying, placed || reproved, !needsVisualLock, let p = pose.body?.position,
      pose.time > (holdProof?.time ?? -.infinity) {
      holdProof = hold(at: p, error: bound)
      let room = holdProof?.fits(now: pose.time, profile: profile, current: space, area: boundary) == true
      outage.proved(from: firstFix ?? pose.time, to: pose.time, room: room)
    }
    if let doubt, live, let p = pose.body?.position, pose.time > (holdProof?.time ?? -.infinity) {
      lastDoubt = time
      holdProof = hold(at: p, error: bound, side: doubt)
      outage.doubted(at: pose.time)
    }
    if let v = t.velocity, live { holdProof?.observe(v) }
    let age = time - min(pose.time, t.receivedAt)
    let margin = 0.08 + pose.sweepBound(age: age, speed: 0,
      braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    // Keep this separate from speed-dependent uncertainty. No part
    // can be spent by the inverse stopping calculation.
    let footprint = SIMD3(repeating: profile.halfExtents.length + margin)
      + SIMD3(unseen, 0, unseen)
    func safeShaft(_ p: SIMD3<Double>) -> Bool {
      guard motion, !needsVisualLock, pose.source == .camera, tracked, p.valid, footprint.valid,
        case let .clear(y, seen) = space.landingShaft(at: p, halfExtents: footprint)
      else { return false }
      return fresh(seen) && y.isFinite && y <= p.y && y >= p.y - 100
    }
    let image = fresh(pictureAt) && pictureAt >= lastPicture
    if image { lastPicture = pictureAt }
    let takingOff = start != nil && !flying && !airborne
    let validFlight = flying || ground || (takingOff && motion && t.flight == .takingOff && t.motorsOn == true)
    let approach = max(profile.gimbalRange.lowerBound, min(profile.gimbalRange.upperBound, -50 * Double.pi / 180))
    let following = follows(t, at: time)
    // A landing that waits for proof or for a person. An interrupted tick
    // or a hover in between does not end it. Flying on does.
    let final = wish.phase == .land || wish.phase == .done || landing != nil
      || seeking != nil || command == .stop || command == .land || command == .groundClear
    waiting = profile.simulated && flying && start != nil && final && !emergency && !following
    if let p = pose.body?.position, tracked, padWait?.left(p) == true { padWait = nil }
    if !final, wish.phase != .hover { padWait = nil }
    if cameraFlight && cameraInterrupted { padWait?.interrupted() }
    if motion, tracked, !coarse, !needsVisualLock {
      inspectionPitch = approach
      if waiting, let p = pose.body?.position {
        var wait = padWait ?? PadWait(from: pose.time, at: p, pitch: lastPitch ?? t.gimbalPitch ?? 0)
        let high = t.height.map { (1.2...2.2).contains($0) } == true && fresh(pose.time, 0.15)
        inspectionPitch = wait.look(pose.time, held: firstFix ?? pose.time,
          goal: high ? profile.gimbalRange.lowerBound : approach, steep: high)
        padWait = wait
      } else if profile.simulated, flying, let p = pose.body?.position, let home = launch {
        let overPad = hypot(p.x - home.x, p.z - home.z) <= 0.1
        let arriving = overPad && wish.phase == .goHome && wish.velocity.length <= 0.03
          && (wish.gimbalPitch ?? 0) < -55 * .pi / 180
        // A look on the way down shows nothing. Do not spend it.
        if fresh(pose.time, 0.15), let h = t.height, (1.2...2.2).contains(h), arriving,
          tiltFloor <= profile.gimbalRange.lowerBound, looks.request(time: time, position: p, final: false) {
          inspectionPitch = profile.gimbalRange.lowerBound
        }
      }
    }
    // Connection mode is fixed for this sortie. Missing pictures cannot downgrade it.
    let clear: Bool
    if profile.simulated, padPicture == .notConnected, let p = pose.body?.position {
      clear = safeShaft(p)
    } else if profile.simulated, motion, tracked, !needsVisualLock, pose.source == .camera,
      fresh(pictureAt, 0.15),
      let start, let p = pose.body?.position, p.valid, footprint.valid,
      let view = landingView, view.time == pictureAt, pose.time == view.time,
      view.camera == pose.camera, view.lens == profile.lens,
      view.covers(p, radius: footprint.x, since: start) {
      switch space.landingShaft(at: p, halfExtents: footprint) {
      case .blocked: clear = false
      case .unknown:
        // A map without recent depth must still prove the open approach
        // down to the measured surface uncertainty band.
        let distance = p.y - view.surface.centre.y - footprint.y
          - view.surface.error - view.surface.relief - view.drift
        clear = distance > 0 && space.freeTravel(from: p, along: [0, -1, 0],
          halfExtents: footprint, limit: distance) == distance
      case .clear(let y, _):
        clear = abs(y - view.surface.centre.y) <= view.surface.error + view.surface.relief
      }
    } else { clear = false }
    currentClear = clear
    // A person's word replaces only the proof of clear ground. The place must
    // be known, the sides free, and nothing seen below. In a descent the
    // aircraft no longer counts as flying, so follow the camera from place to place.
    if down || command == .stop || command == .takeOff { personClear = nil }
    vouched = false
    let known = flying ? tracked : motion && localized && fresh(pose.time) && fresh(pictureAt)
      && pose.usableLock && permitsMotion && start != nil && t.flight == .landing
    if profile.simulated, !coarse, !needsVisualLock, known, footprint.valid,
      let p = pose.body?.position, p.valid, let h = t.height {
      var blocked = false
      if case .blocked = space.landingShaft(at: p, halfExtents: footprint) { blocked = true }
      let error = pose.positionBound(age: 0) + unseen
      if command == .groundClear, !blocked,
        boundary.allows(p, p, box: footprint),
        space.freeTravel(from: p, along: [0, 1, 0], halfExtents: footprint, limit: 0.001) == 0.001 {
        personClear = PersonClear(time: time, place: p, error: error, height: h)
        below = nil
      }
      if blocked { below = p }
      else if clear || (!noRoom && !leaving && below.map { hypot($0.x - p.x, $0.z - p.z) > 1 } == true) { below = nil }
      if personClear?.follow(p, error: error, height: h, at: time) == false { personClear = nil }
      vouched = personClear != nil && !blocked
    } else if personClear?.waits(at: time) == false { personClear = nil }
    canConfirm = false
    if var proof = descentProof {
      if tracked, !coarse, motion, !needsVisualLock, let p = pose.body?.position,
        let v = t.velocity, v.valid, let launchTime = start,
        proof.update(now: time, position: p, speed: v, radius: footprint.x,
          launch: launchTime, shaft: space.landingShaft(at: p, halfExtents: footprint)) {
        descentProof = proof
        canConfirm = (0...0.35).contains(p.y - proof.view.surface.centre.y)
          && (0...0.35).contains(t.height ?? .infinity)
      } else { descentProof = nil }
    }
    if command == .landHere { landing = .operatorLand }
    if command == .stop { landing = .stopped }
    let mandatory = t.confirmationRequestedAt != nil || t.flight == .landing || t.landingDemanded || t.batteryCritical || t.landingReason != nil
    // A frozen or inflated reading must never move the deadline into the future.
    // Check the reserve before any tracking or map failure can request a hover.
    let reserve = max(15, profile.flightSeconds * 0.2)
    if start != nil, motion, let level = t.batteryPercent, (0...100).contains(level) {
      exhaustion = min(exhaustion, time + profile.flightSeconds * (level / 100))
    }
    let depleted = start != nil && !down && exhaustion <= time + reserve
    if command == .land || command == .groundClear { seeking = .operatorLand }
    // Watch the link and position even during a latched hold. A bad planner
    // wish can stop motion, but it cannot count as two seconds of lost position.
    // A camera that stands still while the controller reports travel is
    // no outage to sit out: two seconds, as for any dead source.
    let frozen = flying && !acceptedPose && witness.still
    let supervised = validFlight && (cameraFlight ? live && !frozen : tracked)
    lostSince = down || supervised ? nil : lostSince ?? time
    let unattended = start == nil && (airborne || t.motorsOn == true || t.flight == .takingOff)
    let forced: Reason?
    if mandatory || unattended { forced = .aircraft }
    else if depleted { forced = .battery }
    // Only the battery and the aircraft itself bring it down on something seen.
    else if below != nil { forced = nil }
    else if !fresh(appAt, 3) || time - appAt >= 3 { forced = .silent }
    else if let lostSince, time - lostSince >= 2 { forced = .stale }
    else { forced = nil }
    // A motion packet with a zero count is compatible with drift.
    // The deadline runs even through a latched operator hold.
    if cameraFlight, cameraInterrupted, live, flying, forced == nil, !emergency {
      driftWatch = NetMotion()
      if outage.due(now: time, telemetry: t, proof: holdProof, profile: profile,
        space: space, area: boundary, sure: time - lastDoubt >= 0.5) {
        noRoom = true
        if below == nil {
          driftEmergency = true
          emergency = true
          landing = landing ?? .stale
        }
      }
    }
    if tracked, flying, !coarse, let p = pose.body?.position { flown.add(pose.time, p) }
    standAt = candidate && flying && !coarse ? pose.body?.position : nil
    if let p = standAt { wander.add(pose.time, p, error: pose.positionBound(age: 0), age: time - pose.time) }
    // Told to stand still and carried off half a metre: down. Ahead of every
    // early return, so no veto and no wait can hide it. Without a firm place,
    // fixes half a second apart must agree, gaps between or not.
    let answered = t.flight == .landing || firstLand.map { (progress ?? -.infinity) >= $0 } == true
    // Nothing but a lost place asked for this landing, and no aircraft took it.
    let doubted = landing == .stale && !mustLand && forced == nil && accepted == nil && !answered
    let watched = cameraFlight && flying && forced == nil
      && (emergency ? (roomEmergency || doubted) && !answered : !following)
    let off = hoverAt.flatMap { held in standAt.map { hypot($0.x - held.x, $0.z - held.z) } }
    if let off { offSince = off > 0.5 ? offSince ?? time : nil } else if hoverAt == nil { offSince = nil }
    // A landing cannot steer. Whatever carries the aircraft now also carries it
    // on the way down, so that way must still fit from the last place it was
    // seen at. Time without a place counts in full, short fixes do not restart
    // it. One check for every state, at any distance, in flight as well. Half a
    // second of evidence is part of the sum, and more of it while even a later
    // LAND would fit. A hold or a step that wins ground may go on.
    var late = false
    let moving = time < quietFrom
    if watched, let last = wander.last, let h = t.height, h.isFinite {
      let drift = moving ? wander.pushed : wander.drift
      func fits(_ wait: Double) -> Bool {
        fitsDown(from: last.position, drift: drift, after: time - last.time + wait + Self.landStart,
          height: max(0, h) + readings.heightError, error: last.error, blind: unseen, space: space)
      }
      if fits(0.5) {
        tight = nil
        // Only standing still proves that it fits again.
        roomSince = moving ? nil : roomSince ?? time
      } else {
        roomSince = nil
        if let since = tight, time - since.time >= 0.5 {
          if !fits(0.1) {
            let won = moving && ((last.position - since.place) * drift).sum() < -0.01 * drift.length
            late = !(won || leant && off.map { $0 < since.off - 0.01 } == true)
            tight = (time, off ?? 0, last.position)
          }
        } else if tight == nil { tight = (time, off ?? 0, last.position) }
      }
    } else { (tight, roomSince) = (nil, nil) }
    let strayed = live && offSince.map { placed || time - $0 >= 0.5 } == true
    // More draught than was stated, or something else is wrong. What waits
    // here drifts further, and the shortest way is the one down.
    if watched, !emergency, late || strayed || overdrawn {
      noRoom = true
      if below == nil {
        roomEmergency = !strayed && !overdrawn
        driftEmergency = true
        emergency = true
        roomLanding = landing == nil
        landing = landing ?? .blocked
      }
    } else if let roomSince, time - roomSince >= 0.5, !strayed, !overdrawn, !emergency || roomEmergency {
      // It fits again and no LAND was answered: fly on, or wait as before.
      noRoom = false
      if emergency {
        (emergency, driftEmergency, roomEmergency) = (false, false, false)
        (firstLand, accepted) = (nil, nil)
        if roomLanding { landing = nil }
      }
    }
    // A short doubt must not cost the flight. Ask for what a start needs, for
    // longer each time, and for a way down that fits. A landing that a person,
    // the aircraft or the battery asked for stays.
    if profile.simulated, doubted, command == .none, flying, live, tracked, !needsVisualLock, !witness.still,
      fresh(appAt, 0.25), exhaustion > time + reserve, !strayed, !overdrawn,
      !emergency || roomSince.map({ time - $0 >= 0.5 }) == true {
      let since = provedSince ?? pose.time
      provedSince = since
      if pose.time - since >= provedFor {
        provedFor = min(60, 2 * provedFor)
        (landing, unsafeSince, reacquiring, provedSince) = (nil, nil, nil, nil)
        (emergency, driftEmergency, roomEmergency, noRoom) = (false, false, false, false)
        (firstLand, accepted) = (nil, nil)
      }
    } else { provedSince = nil }
    let arrived = leaving && clear && landing == nil
    // Half the steering is spent against a wind that goes on. Leave while the
    // place and the rest of it are still good. Proofs of the place renew it.
    if below == nil || landing != nil || places.confirms(at: time) { leaving = false }
    else if watched, tracked, blind.most > Self.blindLimit / 2, wander.drift != .zero { leaving = true }
    if let forced {
      emergency = true
      roomEmergency = false
      // Its answer to our own LAND is no demand of the aircraft.
      mustLand = mustLand || depleted || unattended || t.landingDemanded || t.batteryCritical
        || (mandatory && !lastLand.isFinite)
      landing = landing ?? forced
    }
    if landing == nil {
      if !Self.eligible(profile) {
        if ground { return Decision(reason: .locked) }
        landing = .locked
      } else if let start, !airborne && time - start >= Self.liftSeconds { landing = .takeOffTimeout }
    }
    if landing == nil && seeking != nil && (!tracked || !motion || !flying) { landing = seeking }
    var standing: Decision?
    if landing != nil {
      let protected = motion && t.flight == .landing && t.motorsOn == true
      let wait = descend(time, t, down: down, canPush: flying || protected, clear: clear,
        person: command == .landHere)
      // A stop that waits over an unproved pad keeps its place meanwhile. So
      // does a LAND the aircraft never followed, once the ground proof is gone.
      // No stick may cancel a LAND that the aircraft still has time to follow.
      guard wait.action == .none, !following, time - lastLand >= Self.landStart, firstLand == nil || !(clear || vouched), tracked, flying, live, fresh(appAt, 0.25),
        unsafeSince == nil, !needsVisualLock, t.confirmationRequestedAt == nil else { return wait }
      standing = wait
    }
    if landing == nil, !down, time - lastLand < Self.landStart { return Decision(reason: .blocked) }
    if down && (airborne || command != .takeOff) {
      if airborne { landing = .landed }
      return Decision(reason: airborne ? .landed : .grounded)
    }

    if cameraFlight && cameraInterrupted && live && validFlight {
      // Keep the expiry visible to the person without latching an outage.
      // A recovered, consistent lock can resume the mission.
      var hold = Decision(reason: .stale, landing: outage.expired != nil,
        helpReason: .landingSiteUnverified)
      // Only oppose observed height drift back towards the last reliable
      // height. Never translate horizontally or obey planner axes here.
      if flying, fresh(appAt, 0.25), let proof = holdProof, let h = t.height,
        let full = profile.fullStick, let brake = full.braking, let v = t.velocity,
        fresh(t.receivedAt, 0.2), command == .none, permitsMotion || pose.state == .lost {
        hold.sticks.up = proof.heightHold(h, velocity: v.y, error: readings.heightError,
          profile: profile, full: full, brake: brake, current: space, area: boundary)
      }
      return hold
    }
    if down && command == .takeOff && !boundary.ready(at: time) { return Decision(reason: .locked) }
    if !fresh(appAt, 0.25) { return Decision(reason: .silent) }
    guard validFlight, image, fresh(pose.time), sourceOK,
      let battery = t.batteryPercent, (0...100).contains(battery),
      let altitude = t.height, altitude.isFinite, t.velocity?.valid == true, t.attitude?.valid != false,
      t.gimbalPitch?.isFinite != false, localized,
      pose.usableLock, margin.isFinite, pose.velocity?.valid != false,
      let body = pose.body, body.position.valid, body.rotation.unitRotation,
      consistent, wish.velocity.valid, wish.turn.isFinite,
      wish.gimbalPitch?.isFinite != false,
      let full = profile.fullStick, let brake = full.braking, let rise = full.takeOffExcursion
    else {
      if let standing { return standing }
      reacquiring = nil
      unsafeSince = unsafeSince ?? time
      if time - (unsafeSince ?? time) >= 2 && !down {
        landing = .stale
        return descend(time, t, down: false, canPush: false, clear: clear)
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
    if flying && !coarse && tracked { visualProof = (pose.time, space) }
    let position = body.position
    let home = launch ?? position
    // The profile may lower this cap. Only simulation may exceed the hardware ceiling.
    let cruise = profile.simulated ? profile.speedCap : min(1.5, profile.speedCap)
    let extents = profile.halfExtents
    let radius = hypot(extents.x, extents.z)
    // Envelope over every yaw during braking. Include tilt in the vertical extent.
    let vertical = body.rotation.rotate(SIMD3(0, 1, 0))
    let tilt = hypot(vertical.x, vertical.z)
    let box = SIMD3(radius + extents.y * tilt, extents.y + radius * tilt,
      radius + extents.y * tilt) + SIMD3(repeating: margin) + SIMD3(unseen, 0, unseen)
    let launching = down && command == .takeOff
    // Something below, and no room or not for long: go to the nearest proved
    // spot like a landing on request. Without one, no room means keep the place.
    // Never towards what was seen, beside it, or over anything else seen.
    var refuge: SIMD3<Double>?
    if let seen = below, noRoom || leaving, tracked, !coarse,
      let spot = space.nearestLandingSpot(from: position, halfExtents: footprint), spot.valid {
      func free() -> Bool {
        let way = SIMD3(spot.x - position.x, 0, spot.z - position.z), away = SIMD3(position.x - seen.x, 0, position.z - seen.z)
        guard way.length > 0.01 else { return true }
        let unit = way / way.length
        guard (away * unit).sum() >= 0, (seen - spot).length > 2 * footprint.x else { return false }
        // It may start over the thing, and must not come over one again.
        // Once clear of it, the whole error of the place counts too.
        for box in [footprint - SIMD3(unseen, 0, unseen), footprint] {
          var over = true
          for s in stride(from: 0, to: way.length, by: 0.1) {
            if case .blocked = space.landingShaft(at: position + unit * s, halfExtents: box) {
              if !over { return false }
            } else { over = false }
          }
        }
        return true
      }
      refuge = free() ? spot : nil
    }
    let wanted = seeking ?? (flying && (arrived || below != nil && (noRoom || refuge != nil)) ? .blocked : nil)
    let route = returnSeconds.map(ReturnBudget.seconds) ?? returnBudget
    let routeCost: Double?
    if case .seconds(let cost) = route, cost.isFinite, cost >= 0 { routeCost = cost }
    else { routeCost = nil }
    // A planner request has no authority on the next tick. Only a person
    // can enter persistent seeking before there is a verified pad.
    let wantsPad = flying && wanted == nil && (wish.phase == .land || wish.phase == .done)
    let nearPad = hypot(position.x - home.x, position.z - home.z) <= 1.5
    let inspecting = profile.simulated && flying && nearPad && wish.phase == .goHome
    let turning = !wantsPad && wanted == nil && abs(wish.turn) > 0.1 && wish.phase != .hover
    var velocity = !turning && (wish.phase == .explore || wish.phase == .goHome) ? wish.velocity : .zero
    // Assumed simulated inspection pace, consistent with the explorer pad pass.
    if inspecting && velocity.length > 0.23 { velocity *= 0.23 / velocity.length }
    // Dropping a request for a frame does not buy another baseline.
    if let pass = look, !wantsPad,
      hypot(position.x - pass.origin.x, position.z - pass.origin.z) > 0.4 { look = nil }
    if wantsPad, profile.simulated, !clear, !coarse, tracked, let camera = pose.camera,
      camera.rotation.unitRotation, camera.rotation.rotate([0, 0, -1]).y <= -sin(.pi / 4),
      let pitch = t.gimbalPitch, pitch <= -Double.pi / 4, profile.gimbalRange.contains(pitch) {
      let side = SIMD3(cos(body.rotation.heading), 0, sin(body.rotation.heading))
      let pass = look ?? (time: time, origin: position, side: side)
      look = pass
      let elapsed = time - pass.time
      let target = elapsed < 1.5 ? pass.origin + pass.side * 0.12 : pass.origin
      let delta = SIMD3(target.x - position.x, 0, target.z - position.z)
      if elapsed < 3, delta.length > 0.01, delta.length <= 0.12 {
        lookDistance = delta.length
        velocity = delta * min(1, 0.1 / delta.length)
      }
    }
    // Too low for the whole pad to fit the picture at the pitch stop: go up
    // once, inside proved air, before spending the looks.
    let returning = returnOnly
    let low = profile.simulated && flying && wanted == nil && !clear && !coarse && tracked
    if climbTo == nil, low {
      let need = footprint.x + (0.35 + age) * 0.08 + 0.01 + (padPicture == .required ? 0.02 : 0)
      climbTo = Self.lookHeight(radius: need, lens: profile.lens, pitch: profile.gimbalRange.lowerBound)
        .map { $0 + 0.15 } ?? 0
    }
    if low, let climbTo, climbTo > 0, climbTo - altitude <= 0.05 { climbs.arrived() }
    let missing = low && climbs.allowed(at: time)
      ? climbTo.flatMap { $0 <= 2.2 && $0 - altitude > 0.05 ? $0 - altitude : nil } : nil
    var climb: Double?
    if wantsPad || (returnOnly && hypot(position.x - home.x, position.z - home.z) <= 0.1) {
      climb = missing
      if let missing {
        lookDistance = nil
        velocity = SIMD3(0, min(0.2, missing), 0)
      }
    } else { climbTo = nil }
    var diversion: Double?
    if wanted != nil {
      velocity = .zero
      if !clear, let spot = seeking == nil ? refuge : space.nearestLandingSpot(from: position, halfExtents: footprint),
        spot.valid, abs(spot.y - position.y) <= 0.01, safeShaft(spot) {
        let delta = SIMD3(spot.x - position.x, 0, spot.z - position.z)
        if delta.length > 0.01 {
          diversion = delta.length
          // Twice as firm against the wind it flees.
          velocity = delta * min(seeking == nil ? 2 : 1, cruise / delta.length)
        }
      }
    }
    let speed = velocity.length
    let direction = speed > 0 ? velocity / speed : SIMD3(0.0, 1, 0)
    let reaction = 0.35 + age
    func stop(_ v: Double) -> Double { reaction * v + v * v / (2 * brake) }
    let measured = [pose.velocity, t.velocity.map { body.rotation.rotate($0) }].compactMap { $0 }
    let momentum = measured.map(\.length).max() ?? 0
    func uncertainty(_ speed: Double) -> Double {
      pose.sweepBound(age: age, speed: max(momentum, speed), braking: brake, wind: profile.wind)
    }
    func speedForStop(_ distance: Double) -> Double {
      let a = reaction * brake
      return max(0, sqrt(a * a + 2 * brake * distance) - a)
    }
    // Sweep lateral drift from heading uncertainty and residual cross-track momentum.
    let drift = measured.map { stop($0.cross(direction).length) }.max() ?? 0
    let reportedY = home.y + altitude - (launch == nil ? altitude : launchHeight)
    let discrepancy = abs(position.y - reportedY)
    let envelope = box + SIMD3(drift, drift + discrepancy, drift)
    // No stick acts until the hover, and a LAND half way up takes longer than
    // the rest of the climb. So the draught has the whole climb. What the
    // aircraft holds by itself then is not measured and not credited.
    let adrift = launching ? max(lowStart ? Self.startRoom : 0,
      profile.wind * (full.takeOffSeconds ?? Self.liftSeconds)) : 0
    let high = position.y + envelope.y
    let mapCeiling = space.ceiling ?? -.infinity
    let ceiling = min(mapCeiling, boundary.ceiling)
    let requested = launching ? SIMD3(0, 1, 0) : direction
    let local = space.speedLimit(at: position, along: requested)
    let cap = local.isFinite && local > 0 ? min(cruise, local) : 0
    // Simulated translation cannot exceed the wish. Prove that stop first
    // instead of paying for a faster hypothetical command. Keep the local
    // cap for confidence scaling, and both independent momentum proofs.
    let probe = profile.simulated && wanted == nil && !coarse ? min(speed, cap) : cap
    let limit = launching ? rise : speed > 0 ? stop(probe) : 0.001

    // Grow the proof with the candidate speed, not the cruise speed. A narrow
    // corridor can still allow slow travel if every side of the smaller sweep fits.
    func proofRadius(_ distance: Double) -> Double {
      if launching { return uncertainty(0) }
      return uncertainty(distance == stop(probe) ? probe : speedForStop(distance))
    }
    func travel(_ unit: SIMD3<Double>, _ limit: Double) -> Double {
      guard limit.isFinite, limit > 0, envelope.valid else { return 0 }
      // A direction-dependent drift bound should shrink with the distance we actually
      // authorize. Otherwise a long hypothetical stop can seal even a short safe move.
      func fits(_ distance: Double) -> Bool {
        let spread = distance * hypot(unit.x, unit.z) * sin(0.15 + 0.1 * reaction)
        let extra = max(0, proofRadius(distance) + 0.08 - margin)
        let aside = spread + extra + adrift
        let swept = envelope + SIMD3(aside, extra, aside)
        let end = position + unit * distance
        guard swept.valid, position.y + swept.y + max(0, unit.y * distance) < ceiling,
          boundary.allows(position, end, box: swept) else { return false }
        let d = space.freeTravel(from: position, along: unit, halfExtents: swept, limit: distance)
        guard d == distance else { return false }
        if coarse {
          guard let proof = visualProof, let mapped = space as? any CoarseFlightSpace,
            let previous = proof.map as? any CoarseFlightSpace,
            previous.freeTravel(from: position, along: unit, halfExtents: swept, limit: distance) == distance,
            previous.preservesClearance(from: position, to: end, halfExtents: swept, provedBy: proof.time),
            mapped.preservesClearance(from: position, to: end, halfExtents: swept, provedBy: proof.time)
          else { return false }
        }
        return true
      }
      if fits(limit) { return limit }
      // Only translation may be shortened. Never truncate a launch, braking path or diversion.
      guard !launching, speed > 0, unit == direction, limit == stop(probe) else { return 0 }
      var lo = 0.0, hi = limit
      for _ in 0..<14 {
        let mid = (lo + hi) / 2
        if fits(mid) { lo = mid } else { hi = mid }
      }
      return lo
    }
    let free = travel(requested, limit)
    var blocked = !mapCeiling.isFinite || cap <= 0 || free <= 0
    if coarse && (velocity.y < 0 || turning) { blocked = true }
    // No step after which the way down no longer fits, with the second it may
    // take to notice that. Stopping costs no room then. A step that wins ground
    // against the wind may always go on.
    func lands(after step: SIMD3<Double>) -> Bool {
      guard profile.simulated, flying, !coarse, let last = wander.last else { return true }
      let wind = wander.pushed, push = (step * wind).sum()
      guard wind != .zero, push > -(wind * wind).sum() else { return true }
      return fitsDown(from: last.position, drift: wind, after: age + 1 + Self.landStart,
        height: max(0, altitude) + readings.heightError, error: last.error, blind: unseen, space: space,
        ahead: step * (reaction + step.length / (2 * brake)))
    }
    if speed > 0, !launching, !lands(after: direction * min(speed, cap)) { blocked = true }
    if launching, let pads = mission?.launches, !pads.isEmpty,
      !pads.contains(where: { ($0 - position).length < 0.05 }) { blocked = true }
    for actual in measured {
      let v = actual.length
      if v > 0 {
        // Without a planned move the sweep below covers a turn in any direction.
        let calm = profile.simulated && speed == 0 ? (leant ? 0.25 : 0.1) : 0.03
        if v > calm && (turning || (speed > 0 && (actual * direction).sum() < v * cos(0.1))) {
          blocked = true
        }
        let distance = stop(v)
        if high + distance * max(0, actual.y / v) > ceiling || travel(actual / v, distance) < distance { blocked = true }
      }
    }
    if hoverAt != nil, let v = t.velocity, let offset = headingOffset,
      let dt = priorMotion.map({ t.receivedAt - $0.receivedAt }), (0...0.2).contains(dt) {
      seenDrift.add(v.yawed(yaw + offset) * dt, against: leant ? wander.command * dt : .zero)
    }
    // Go back to the place the aircraft was told to keep. Prove the whole way
    // or stay neutral. Never on a doubted fix. Below 5 cm/s the controller
    // reads zero, so a draught and a sliding camera look the same. Steering
    // then may move a still aircraft away unseen: charge every metre of it,
    // ask for help, and stop after half a metre. Only as many metres as the
    // controller itself reported on the way out are free on the way back. A
    // slide under a lasting draught of a whole count stays hidden.
    let noise = pose.positionBound(age: 0) + 0.02
    if profile.simulated, flying, !coarse, tracked, let held = hoverAt {
      slowSum.add(pose.time, position, back: SIMD3(held.x - position.x, 0, held.z - position.z),
        noise: noise, confirmed: places.confirms(at: time))
    } else { slowSum.clear() }
    func holdBack(_ reason: Reason = .blocked, pitch: Double? = nil) -> Decision? {
      guard profile.simulated, flying, !coarse, tracked, let held = hoverAt else { return nil }
      var back = SIMD3(held.x - position.x, 0, held.z - position.z)
      guard back.length <= 0.5 else { return nil }
      let summed = slowSum.speed != .zero && !blocked
      if summed { back = back * min(1, 0.2 / max(0.2, back.length)) + slowSum.speed }
      guard back.length > (summed ? 0.005 : leant ? noise / 2 : noise) else { return nil }
      let unit = back / back.length
      let confirmed = seenDrift.owes(back)
      guard confirmed || blind.most(adding: unit * 0.05) < Self.blindLimit else { return nil }
      let way = max(back.length, stop(0.2))
      let local = space.speedLimit(at: position, along: unit)
      guard local.isFinite, local > 0 else { return nil }
      // If the reports were wrong, the aircraft is that much further along than
      // the camera says. The body must fit there as well.
      let hull = SIMD3(radius + extents.y * tilt, extents.y + radius * tilt, radius + extents.y * tilt)
        + SIMD3(repeating: pose.positionBound(age: age))
      let beyond = back.length + unseen + seenDrift.paid
      guard seenDrift.paid == 0 || space.freeTravel(from: position, along: unit, halfExtents: hull,
        limit: beyond) == beyond else { return nil }
      var pace = 0.0
      if !blocked, travel(unit, way) == way {
        pace = pose.motionLimit(age: age, clearance: proofRadius(way), travel: way, braking: brake,
          cap: min(0.2, back.length, cruise, local, full.right, full.forward), wind: profile.wind)
      } else if journey == .zero, pose.time - (firstFix ?? pose.time) >= Self.firmSeconds,
        flown.covers(from: position, to: position + back, at: pose.time) {
        // The margins around the body are closed, by a cell beside it or by
        // the drift itself. The aircraft was in this very air seconds ago. Ask
        // the map only for the body and its stated error: a hit inside that,
        // new or old, still closes the way.
        let aside = measured.map { stop($0.cross(unit).length) }.max() ?? 0
        let body = hull + SIMD3(unseen + aside, discrepancy, unseen + aside)
        let end = position + back
        if body.valid, mapCeiling.isFinite, position.y + body.y < ceiling,
          boundary.allows(position, end, box: body),
          space.freeTravel(from: position, along: unit, halfExtents: body, limit: back.length) == back.length {
          pace = min(0.15, back.length, cruise, local, full.right, full.forward) * pose.confidence
        }
      }
      guard pace > 0 else { return nil }
      if summed { slowSum.used(at: pose.time) }
      let v = body.rotation.boundedVelocity(unit, speed: pace)
      leaning = true
      blindSpeed = unit * pace
      return Decision(reason: reason, sticks: Sticks(right: v.x / full.right,
        up: v.y / full.up, forward: -v.z / full.forward, turn: 0), gimbalPitch: pitch,
        helpReason: !confirmed && unseen > Self.blindLimit / 2 ? .landingSiteUnverified : nil)
    }
    if var wait = standing {
      wait.sticks = holdBack()?.sticks ?? .neutral
      return wait
    }
    let available = profile.flightSeconds * (battery / 100)
    let seconds = min(available, exhaustion - time)
    let returnSpeed = min(cap > 0 ? cap : 0.5, full.right, full.up, full.forward) * pose.confidence
    if let wanted, clear || vouched {
      landing = wanted
      return descend(time, t, down: down, canPush: flying, clear: clear)
    }
    // This dominates translation, turn, diversion and boundary recovery.
    // Stop, LAND, aircraft demands and the battery deadline still win.
    let minimumBudget = max(routeCost ?? 0, (home - position).length / returnSpeed)
    if flying && seconds <= reserve + minimumBudget { returnOnly = true }
    guard permitsMotion else { return Decision(reason: .blocked) }
    let currentBox = box + SIMD3(0, discrepancy, 0)
    if flying && (!boundary.allows(position, position, box: currentBox) || high >= ceiling) {
      // Ignore every planner axis and gimbal command until back inside. Stop before
      // choosing a route and require a second independently fresh position and motion.
      if outsideAt == nil { outsideAt = time }
      let settled = measured.allSatisfy { $0.length <= 0.03 }
      guard let since = outsideAt, t.receivedAt > since, pose.time > since,
        settled || reentering else { return Decision(reason: .recovering) }
      let recoveryCap = min(0.25, cruise, full.right, full.forward, full.up)
      let recoveryRadius = uncertainty(recoveryCap)
      let recoveryBox = currentBox + SIMD3(repeating: max(0, 0.08 + recoveryRadius - margin))
      if !coarse, wanted == nil, mapCeiling.isFinite, recoveryBox.valid,
        position.y + recoveryBox.y < ceiling,
        let end = boundary.entry(from: position, box: recoveryBox, previous: inside, space: space) {
        let distance = (end - position).length
        let inward = (end - position) / distance
        let localLimit = space.speedLimit(at: position, along: inward)
        let speed = pose.motionLimit(age: age, clearance: recoveryRadius, travel: distance,
          braking: brake, cap: min(recoveryCap, localLimit), wind: profile.wind)
        if localLimit.isFinite, speed > 0, seconds > reserve + distance / speed + 3,
          measured.allSatisfy({ v in
            v.length <= 0.03 || ((v * inward).sum() >= v.length * cos(0.1) && stop(v.length) <= distance)
          }) {
          reentering = true
          let local = body.rotation.boundedVelocity(inward, speed: speed)
          return Decision(reason: .recovering, sticks: Sticks(right: local.x / full.right,
            up: local.y / full.up, forward: -local.z / full.forward, turn: 0))
        }
      }
      reentering = false
      guard settled, clear, !wantsPad else { return Decision(reason: .recovering, helpReason: .reentryBlocked) }
      landing = .recovering
      return descend(time, t, down: false, canPush: flying, clear: true)
    }
    if flying {
      outsideAt = nil
      reentering = false
      inside = position
    }
    // Price the very same proved route at the threshold and at submission.
    // Start early enough to absorb one late update and acceleration from hover.
    let enRoute = profile.simulated && flying && wanted == nil
      && hypot(position.x - home.x, position.z - home.z) > 0.1
    func prove(_ path: HomeRoute?) -> (sticks: Sticks, price: Double, travel: Double)? {
      guard enRoute, routeCost != nil, !coarse, tracked, mapCeiling.isFinite else { return nil }
      return homeward(path, from: position, home: home, pose: pose,
        space: space, measured: measured, clearance: box + SIMD3(0, discrepancy, 0),
        ceiling: ceiling, age: age, full: full, brake: brake)
    }
    var proved = prove(homeRoute)
    // A scalar budget is never corridor evidence. If the explorer is
    // returning around a corner without points, try its heading up to
    // the projection of home, then prove the remaining leg as well.
    if proved == nil, homeRoute == nil, wish.phase == .goHome, speed > 0,
      direction.y == 0 {
      let end = SIMD3(home.x, position.y, home.z)
      let along = ((end - position) * direction).sum()
      let bend = position + direction * along
      if along > 0.05 && (end - bend).length > 0.05 {
        proved = prove(HomeRoute(time: pose.time, points: [bend, end],
          travelSeconds: 0, landingSeconds: 0))
      }
    }
    let budget = max(minimumBudget,
      proved.map { $0.price + 2 } ?? 0)
    // The pad look gets its height only while time and proved air allow.
    func ascend(_ reason: Reason, spare: Double) -> Decision? {
      guard let climb, !blocked, seconds > reserve + climb / 0.1 + spare,
        travel(direction, climb) == climb else { return nil }
      let pace = pose.motionLimit(age: age, clearance: proofRadius(climb), travel: climb,
        braking: brake, cap: min(speed, cap, full.up), wind: profile.wind)
      let v = body.rotation.boundedVelocity(direction, speed: pace)
      climbs.rose(at: time)
      // All looks belong to the height that can prove the pad.
      looks = PadLooks()
      padWait = nil
      look = nil
      return Decision(reason: reason, sticks: Sticks(right: v.x / full.right,
        up: v.y / full.up, forward: -v.z / full.forward, turn: 0),
        gimbalPitch: inspectionPitch, helpReason: .landingSiteUnverified)
    }
    if returnOnly || seconds <= reserve + budget {
      if down { return Decision(reason: .battery) }
      // Crossing the planning threshold permanently rules out exploring.
      // It need not strand us at a distant unverified site. Reprove the
      // entire substitute route on every tick, even if the estimate recovers.
      returnOnly = true
      if enRoute {
        if let proved, seconds - reserve > proved.travel {
          return Decision(reason: .battery, sticks: proved.sticks,
            gimbalPitch: nearPad ? approach : nil)
        }
        if !clear {
          return Decision(reason: .battery, gimbalPitch: inspectionPitch,
            helpReason: .landingSiteUnverified)
        }
      }
      // Over the pad the next tick can ask for the height of a pad look.
      if !returning, !enRoute, missing != nil, seconds > reserve + 30 {
        return Decision(reason: .battery, gimbalPitch: inspectionPitch,
          helpReason: .landingSiteUnverified)
      }
      if let up = ascend(.battery, spare: 15) { return up }
      landing = .battery
      return descend(time, t, down: false, canPush: false, clear: clear)
    }
    if routeCost == nil && wanted == nil {
      var search = Decision(reason: .noWayHome, helpReason: .noWayHome)
      if let back = holdBack() {
        search.sticks = back.sticks
        return search
      }
      // Match the simulated stationary turn limit. Require both independent
      // angular histories and a full hover sweep. Never pass translation.
      func slow(_ delta: Double, elapsed: Double) -> Bool {
        elapsed > 0 && elapsed <= 0.5 && abs(atan2(sin(delta), cos(delta))) <= 0.05 * elapsed
      }
      if profile.simulated, flying, !blocked, !coarse, wish.phase == .turn,
        wish.velocity == .zero, pose.velocity != nil, momentum <= 0.03,
        let previous = priorMotion, let priorYaw = previous.attitude?.y,
        let old = priorPose, let origin = old.body,
        slow(yaw - priorYaw, elapsed: t.receivedAt - previous.receivedAt),
        slow(body.rotation.heading - origin.rotation.heading, elapsed: pose.time - old.time),
        (position - origin.position).length <= 0.03 * (pose.time - old.time) {
        search.sticks.turn = max(-0.04, min(0.04, wish.turn)) * pose.confidence / max(1, full.turn)
      }
      return search
    }
    if wantsPad {
      // Charge the residual stop, including both horizontal half-bins of
      // a rounded controller speed, to the actual verified footprint.
      let brakingRadius = footprint.x + stop(momentum + hypot(0.05, 0.05))
      let settled = padPicture == .required
        ? landingView?.covers(position, radius: brakingRadius, since: start ?? time) == true
        : momentum <= 0.1 && space.provesLanding(position, radius: brakingRadius, now: time)
      if clear && settled {
        landing = .explorer
        return descend(time, t, down: false, canPush: flying, clear: true)
      }
      if let up = ascend(.explorer, spare: budget + 25) { return up }
      if let distance = lookDistance, !blocked, seconds > reserve + budget + 25,
        stop(momentum) <= distance, travel(direction, distance) == distance {
        let pace = pose.motionLimit(age: age, clearance: proofRadius(distance), travel: distance,
          braking: brake, cap: min(speed, cap, full.right, full.forward, full.up), wind: profile.wind)
        let v = body.rotation.boundedVelocity(direction, speed: pace)
        return Decision(reason: .explorer, sticks: Sticks(right: v.x / full.right,
          up: v.y / full.up, forward: -v.z / full.forward, turn: 0),
          gimbalPitch: inspectionPitch, helpReason: .landingSiteUnverified)
      }
      return Decision(reason: .explorer, sticks: holdBack()?.sticks ?? .neutral, gimbalPitch: inspectionPitch,
        helpReason: clear ? nil : .landingSiteUnverified)
    }
    if let wanted {
      guard let diversion, !blocked, seconds > reserve + diversion / returnSpeed + 3,
        travel(direction, diversion) >= diversion else {
        return Decision(reason: wanted, sticks: holdBack()?.sticks ?? .neutral,
          gimbalPitch: inspectionPitch, landing: seeking != nil, helpReason: .noSafeDiversion)
      }
    }
    if blocked { return holdBack() ?? Decision(reason: .blocked) }
    if launching {
      guard let lockStart, pose.time - lockStart >= 0.2 else { return Decision(reason: .locked) }
      exhaustion = time + available
      start = time
      headingOffset = body.rotation.heading - yaw
      launchError = pose.positionBound(age: 0)
      launchHeight = altitude
      launch = position
      return Decision(reason: .takingOff, action: .takeOff)
    }
    guard flying else { return Decision(reason: .takingOff) }
    launch = home
    if !coarse, !checked, rising == nil, !overdrawn { return Decision(reason: .takingOff) }

    let lower = profile.simulated ? max(profile.gimbalRange.lowerBound, -55 * Double.pi / 180) : profile.gimbalRange.lowerBound
    let pitch = inspecting ? inspectionPitch : wish.gimbalPitch.map { min(profile.gimbalRange.upperBound, max(lower, $0)) }

    // Nine centimetres of slow drift that the controller reads as zero would
    // cost the position its proof, so a planned turn steers back as well. Slow
    // enough that the heading is off by 0.1 rad at most when the sticks act.
    let turn = coarse || wanted != nil || wish.phase == .hover ? 0 : min(1, max(-1, wish.turn / full.turn)) * pose.confidence
    if speed == 0, var back = holdBack(.explorer, pitch: pitch) {
      let most = 0.1 / reaction / full.turn
      back.sticks.turn = min(most, max(-most, turn))
      return back
    }

    // Invert reaction*v + v²/(2*a) <= free. A common scale preserves the checked direction
    // when a single body axis saturates.
    // motionLimit first tests its cap times confidence. Offer the proved
    // wish directly when possible, avoiding a round trip through the inverse.
    // Retain the original cap whenever confidence is the tighter constraint.
    let commandCap = min(cap, probe / pose.confidence)
    let allowed = pose.motionLimit(age: age, clearance: proofRadius(free), travel: free,
      braking: brake, cap: commandCap, wind: profile.wind)
    let bodyMotion = body.rotation.boundedVelocity(direction, speed: min(speed, allowed))
    let scaled = bodyMotion / SIMD3(full.right, full.up, full.forward)
    let axes = scaled / max(1, scaled.max(), -scaled.min())
    return Decision(reason: wanted ?? .explorer,
      sticks: Sticks(right: axes.x, up: axes.y, forward: -axes.z, turn: turn),
      gimbalPitch: wanted == nil ? pitch : nil, landing: seeking != nil)
  }

  /// Lowest height in metres from which the ground this far behind the point
  /// below still fits the picture. Nil if no height shows even that point.
  static func lookHeight(radius: Double, lens: Lens, pitch: Double) -> Double? {
    let half = (1 - lens.cy) / lens.fy
    let rear = (half * sin(-pitch) - cos(pitch)) / (sin(-pitch) + half * cos(pitch))
    return rear > 0 ? radius / rear + 0.03 : nil
  }

  /// Simulated seconds before reserve. Travel includes settling on each leg.
  public static func returnPrice(travel: Double, landing: Double) -> Double {
    max(20, landing) + travel
  }

  /// A scalar estimate gives no corridor. Without waypoints the
  /// default candidate is a level run to the pad.
  private func homeward(_ route: HomeRoute?, from position: SIMD3<Double>, home: SIMD3<Double>,
    pose: PoseEstimate, space: any FreeSpace, measured: [SIMD3<Double>],
    clearance: SIMD3<Double>, ceiling: Double, age: Double,
    full: StickCalibration, brake: Double) -> (sticks: Sticks, price: Double, travel: Double)?
  {
    let path = route ?? HomeRoute(time: pose.time, points: [[home.x, position.y, home.z]],
      travelSeconds: 0, landingSeconds: 0)
    guard path.time == pose.time, (1...32).contains(path.points.count),
      path.travelSeconds.isFinite, path.travelSeconds >= 0,
      path.landingSeconds.isFinite, path.landingSeconds >= 0,
      let end = path.points.last, end.x == home.x, end.z == home.z,
      (0.65...2.2).contains(end.y - home.y), let body = pose.body else { return nil }
    // Assumed simulated pad pass (14 s), descent (6 s), and 2 s per bend.
    var from = position, travelTime = 0.0
    var command: Sticks?
    let reaction = 0.35 + age
    let momentum = measured.map(\.length).max() ?? 0
    let stopping = reaction * momentum + momentum * momentum / (2 * brake)
    for point in path.points {
      let delta = point - from
      let distance = delta.length
      guard point.valid, distance > 0 else { return nil }
      let direction = delta / distance
      let local = space.speedLimit(at: from, along: direction)
      guard local.isFinite, local > 0 else { return nil }
      let cap = min(0.22, local, profile.speedCap, full.right, full.forward, full.up)
      let radius = pose.sweepBound(age: age, speed: max(cap, momentum), braking: brake, wind: profile.wind)
      let speed = pose.motionLimit(age: age, clearance: radius, travel: distance,
        braking: brake, cap: cap, wind: profile.wind)
      let spread = hypot(delta.x, delta.z) * sin(0.15 + 0.1 * reaction)
      let swept = clearance + SIMD3(repeating: radius + stopping) + SIMD3(spread, 0, spread)
      guard speed > 0, swept.valid, max(from.y, point.y) + swept.y < ceiling,
        boundary.allows(from, point, box: swept),
        space.freeTravel(from: from, along: direction, halfExtents: swept, limit: distance) == distance
      else { return nil }
      travelTime += distance / speed + 2 + reaction + speed / brake
      if command == nil {
        guard stopping <= distance, measured.allSatisfy({ v in
          v.length <= 0.03 || (v * direction).sum() >= v.length * cos(0.1)
        }) else { return nil }
        let v = body.rotation.boundedVelocity(direction, speed: speed)
        command = Sticks(right: v.x / full.right, up: v.y / full.up, forward: -v.z / full.forward, turn: 0)
      }
      from = point
    }
    // Inspection starts the return early. Only travel, including
    // braking and settling, must still fit ahead of the hard reserve.
    let travel = max(travelTime, path.travelSeconds)
    let price = Self.returnPrice(travel: travel, landing: path.landingSeconds)
    return command.map { ($0, price, travel) }
  }

  /// A return the guard refuses while the wind carries the aircraft off. As
  /// in a hover: half a metre, then down while there is room. Only distance
  /// really flown makes good what the wind took.
  private mutating func failedReturn(_ decision: Decision, wish: FlightWish) -> Bool {
    guard landing == nil, let place else { return false }
    defer { returnPlace = place }
    let far = launch.map { hypot(place.x - $0.x, place.z - $0.z) > 0.1 } == true
    guard far, returnOnly || (wish.phase == .goHome && wish.velocity.length > 0.03) else {
      lostGround = .zero
      return false
    }
    let moved = place - (returnPlace ?? place)
    if decision.sticks == .neutral {
      lostGround += SIMD3(moved.x, 0, moved.z)
    } else { lostGround *= max(0, 1 - moved.length / max(0.01, lostGround.length)) }
    return lostGround.length > 0.5
  }

  /// With a reliable camera, require net progress on both independent
  /// channels before testing the remaining descent corridor. A short arc
  /// of normal sway is insufficient evidence of a failed neutral hold.
  private mutating func failedHold(_ decision: Decision, now: Double, telemetry t: Telemetry,
    space: any FreeSpace) -> Bool {
    guard !follows(t, at: now), decision.sticks == .neutral, decision.action == .none,
      decision.needsHelp || decision.reason == .blocked || decision.reason == .recovering,
      t == lastMotion, (0...0.2).contains(now - t.receivedAt), t.flight == .flying,
      t.motorsOn == true, let h = t.height, h.isFinite, let offset = headingOffset,
      let proof = holdProof, (0...0.5).contains(now - proof.time)
    else { driftWatch = NetMotion(); return false }
    guard let displacement = driftWatch.read(t, window: 8, position: proof.position) else { return false }
    let direction = displacement.yawed(offset)
    let horizon = max(0, h) / Self.landSpeed + Self.landStart + now - proof.time
    let distance = (proof.speed + max(0.45, profile.wind)) * horizon
    let box = proof.box(profile.halfExtents.length + 0.08 + proof.error)
    let end = proof.position + direction * distance
    return !boundary.allows(proof.position, end, box: box)
      || space.freeTravel(from: proof.position, along: direction,
        halfExtents: box, limit: distance) != distance
  }

  /// Does a body that drifts on, and comes down after this time, stay in air
  /// that the area and both maps clear? The whole drift at flight height, then
  /// for each height the drift until it passes there, so a table beside it
  /// counts. Unproved air closes a height. Straight below it does not: there
  /// the drift takes nothing away, and coming down sooner proves no more.
  private func fitsDown(from p: SIMD3<Double>, drift: SIMD3<Double>, after: Double, height: Double,
    error: Double, blind: Double, space: any FreeSpace, ahead: SIMD3<Double> = .zero) -> Bool {
    let pace = drift.length
    guard pace > 0 else { return true }
    // It may stop anywhere on the rest of its step. One box holds all of it.
    let p = p + SIMD3(ahead.x / 2, 0, ahead.z / 2)
    let along = drift / pace
    let maps = [holdProof?.map, space].compactMap { $0 }, areas = [holdProof?.boundary, boundary].compactMap { $0 }
    let e = profile.halfExtents, aside = SIMD3(blind + abs(ahead.x) / 2, 0, blind + abs(ahead.z) / 2)
    let wide = SIMD3(repeating: e.length + 0.08 + error) + aside
    // Where the margins are closed already, ask for the body and its error.
    let body = SIMD3(hypot(e.x, e.z), e.y, hypot(e.x, e.z)) + SIMD3(repeating: error) + aside
    func clear(_ q: SIMD3<Double>, _ box: SIMD3<Double>, _ limit: Double) -> Bool {
      areas.allSatisfy { $0.allows(q, q + along * limit, box: box) } && maps.allSatisfy {
        $0.freeTravel(from: q, along: along, halfExtents: box, limit: limit) == limit
      }
    }
    // The floor is the lowest the map shows on the way, not the launch point.
    func depth(_ reach: Double) -> Double {
      var most = -Double.infinity, known = true
      for part in [0, 0.5, 1] {
        let q = p + along * (reach * part)
        let floors = maps.compactMap { $0.ground(at: [q.x, q.z]) }.map { p.y - $0.height + $0.error }
        if let d = floors.max() { most = max(most, d) } else { known = false }
      }
      return max(0, known ? most : max(most, height))
    }
    let first = pace * (after + height / Self.landSpeed)
    let deep = depth(pace * (after + depth(first) / Self.landSpeed))
    let whole = pace * (after + deep / Self.landSpeed)
    guard clear(p, clear(p, wide, 0.001) ? wide : body, whole) else { return false }
    // The last 20 cm belong to the floor and its noise.
    let low = deep - 0.2
    var top = 0.0
    while top < low - body.y {
      let bottom = min(top + 0.25, low - body.y), slab = SIMD3(0, (bottom - top) / 2, 0)
      let q = p - SIMD3(0, (top + bottom) / 2, 0)
      if let box = [wide, body].first(where: { bottom + $0.y <= low + 1e-9 && clear(q, $0 + slab, 0.001) }),
        !clear(q, box + slab, pace * (after + bottom / Self.landSpeed)) { return false }
      top = bottom
    }
    return true
  }

  /// Is the aircraft on its way down? It reports a landing or loses height. A
  /// LAND gets the slowest start to show that.
  private func follows(_ t: Telemetry, at now: Double) -> Bool {
    guard let firstLand else { return false }
    return t.flight == .landing || now - max(firstLand, progress ?? firstLand) < Self.landStart
  }

  private func plausible(_ pose: PoseEstimate, _ position: SIMD3<Double>) -> Bool {
    guard let old = lastPose, let previous = old.body else { return true }
    let dt = pose.time - old.time
    if dt == 0 {
      // A place proof may arrive between two fixes.
      var same = pose
      same.place = old.place
      return same == old
    }
    guard let q = pose.body?.rotation, let rate = profile.fullStick?.turn else { return false }
    let angle = 2 * acos(min(1, abs((previous.rotation * q).sum())))
    let speed = max(2, min(profile.speedCap, pose.velocity?.length ?? 0))
    // A camera lost in the automatic climb comes back wherever that ended.
    // Height, heading and drift then have to match the controller's.
    let climbed = start != nil && hovered.map { old.time < $0.time } != false && dt <= Self.liftSeconds
    let gone = climbed ? dt : min(dt, 0.5)
    return dt > 0 && angle <= rate * gone + 0.05
      && (previous.position - position).length <= speed * gone + old.error + pose.error + 0.05
  }

  /// Only a successful response to our ordinary LAND can begin stall evidence.
  public mutating func landAccepted(at time: Double) {
    guard landing != nil, lastLand.isFinite, time.isFinite, time >= lastLand else { return }
    accepted = accepted ?? time
  }

  private mutating func descend(_ now: Double, _ t: Telemetry, down: Bool, canPush: Bool,
    clear: Bool, person: Bool = false) -> Decision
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
    else if !clear && !vouched { decision.helpReason = .landingSiteUnverified }
    else if unattended {
      decision.helpReason = accepted == nil ? .landingUnacknowledged : .descentStalled
    }
    // Recheck every attempt, including retries after an ACK. At the return
    // threshold ask for help while time remains. At hard reserve do not wait.
    decision.personClear = vouched && !clear
    guard clear || vouched || person || (emergency && (below == nil || mustLand)) else {
      if profile.simulated { decision.gimbalPitch = inspectionPitch }
      return decision
    }
    if let request = t.confirmationRequestedAt, (0...0.5).contains(now - request),
      canPush, t.flight == .landing, accepted != nil, (clear || vouched || person || canConfirm),
      (person || now - lastLand >= 1) {
      decision.carriedProof = canConfirm && !clear && !vouched && !person
      decision.action = .confirmLanding
      lastLand = now
    } else if person && !waiting && canPush && accepted != nil {
      decision.action = .forceLand
      lastLand = now
    } else if now - lastLand >= 1 && (lastLand == -.infinity || now - (progress ?? lastLand) >= 1) {
      firstLand = firstLand ?? now
      // Force needs the guard's own proof. A person's word is not enough.
      decision.action = !waiting && stalled && stationary && clear && Self.eligible(profile) ? .forceLand : .land
      lastLand = now
    }
    return decision
  }
}

/// A person's word about the ground below one place. Ends 0.3 m sideways with
/// both stated errors counted in, on a climb, after 30 s without a new press,
/// or two seconds after the place was last known.
private struct PersonClear: Sendable {
  let time: Double
  private let place: SIMD3<Double>
  private let error: Double
  private var last: SIMD3<Double>
  private var lastTime: Double
  private var low: SIMD2<Double>

  init(time: Double, place: SIMD3<Double>, error: Double, height: Double) {
    self.time = time
    self.place = place
    self.error = error
    last = place
    lastTime = time
    low = [place.y, height]
  }
  func waits(at now: Double) -> Bool { now - time <= 30 && now - lastTime <= 2 }
  mutating func follow(_ p: SIMD3<Double>, error e: Double, height: Double, at now: Double) -> Bool {
    // A count is 10 cm and the pressure may wander 7 cm.
    guard waits(at: now), hypot(p.x - place.x, p.z - place.z) + error + e <= 0.3,
      (p - last).length <= 2 * (now - lastTime) + error + e + 0.05,
      p.y <= low.x + 0.15 + e, height <= low.y + 0.25 else { return false }
    last = p
    lastTime = now
    low = [min(low.x, p.y), min(low.y, height)]
    return true
  }
}

/// Compares place proofs with the running position. A single answer clears
/// nothing. Three must agree, and between them the controller must have turned
/// or tilted the camera and the pictures must have followed it: two agreeing
/// pictures of one view share their error, and a frozen picture cannot follow.
/// Two such moves make a chance match or a single wrong answer visible. More
/// proofs add nothing, since all share the error of the phone scan.
struct PlaceWitness: Sendable {
  /// Real proofs state 10 to 12 cm, the worst 18. What a proof states stays
  /// in every sweep, so a wide one costs room and no safety.
  static let widest = 0.15
  private struct Sample: Sendable {
    let time, yaw: Double
    let pitch: Double?
    let position: SIMD3<Double>
    let bound: Double
  }
  private struct Seen: Sendable {
    let proof: PlaceProof
    let yaw: Double
    let pitch: Double?
    /// As far as the running position may be wrong if this proof is right.
    let open: Double
  }
  private var path = [Sample]()
  private var agreed = [Seen]()
  private var used = [UInt64]()
  private var newest = -Double.infinity
  /// Metres between the last two refusing proofs and the running position.
  private(set) var against: Double?
  private var refused = 0
  /// Whether this tracker supplies proofs at all.
  private(set) var offered = false
  /// Time of the picture that last completed a confirmation.
  private var confirmedAt = -Double.infinity
  /// Confirmed lately, and nothing has spoken against it since.
  func confirms(at now: Double) -> Bool { now - confirmedAt <= 10 }

  private static func turn(_ a: Double, _ b: Double) -> Double { atan2(sin(a - b), cos(a - b)) }

  /// No new proof of any kind for ten seconds.
  func silent(at now: Double) -> Bool { now - newest > 10 }
  mutating func forgive() { (against, refused) = (nil, 0) }

  /// Running fixes only count in one unbroken piece.
  mutating func lost() {
    path.removeAll()
    agreed.removeAll()
    confirmedAt = -.infinity
  }
  mutating func fly(_ time: Double, _ p: SIMD3<Double>, bound: Double, yaw: Double, pitch: Double?) {
    guard time > (path.last?.time ?? -.infinity) else { return }
    if time - (path.last?.time ?? time) > 0.5 { lost() }
    path.append(Sample(time: time, yaw: yaw, pitch: pitch, position: p, bound: bound))
    path.removeAll { $0.time < time - 4 }
  }

  /// The limit in metres that the proofs cover, once there are enough.
  mutating func add(_ proof: PlaceProof, now: Double) -> Double? {
    offered = true
    guard proof.pictureTime > newest, proof.pictureTime <= now, !used.contains(proof.pictureID),
      proof.position.valid, proof.yaw.isFinite, proof.pitch.isFinite,
      proof.horizontalLimit > 0, proof.horizontalLimit <= Self.widest,
      proof.verticalLimit > 0, proof.verticalLimit <= Self.widest else { return nil }
    newest = proof.pictureTime
    used.append(proof.pictureID)
    if used.count > 64 { used.removeFirst() }
    // A search takes time. Compare with where the aircraft was in that picture.
    guard now - proof.pictureTime <= 3,
      let at = path.min(by: { abs($0.time - proof.pictureTime) < abs($1.time - proof.pictureTime) }),
      abs(at.time - proof.pictureTime) <= 0.06 else { return nil }
    let d = proof.position - at.position
    let off = hypot(d.x, d.z)
    guard off <= proof.horizontalLimit + at.bound, abs(d.y) <= proof.verticalLimit + at.bound else {
      return refuse(max(off, abs(d.y)))
    }
    let seen = Seen(proof: proof, yaw: at.yaw, pitch: at.pitch, open: proof.horizontalLimit + off)
    if let last = agreed.last {
      guard proof.pictureTime - last.proof.pictureTime <= 10 else {
        agreed = [seen]
        return nil
      }
      let turned = Self.turn(at.yaw, last.yaw)
      let tilted = at.pitch.flatMap { new in last.pitch.map { new - $0 } } ?? 0
      // The same view again is no second witness, but no lie either.
      guard max(abs(turned), abs(tilted)) >= 0.1 else { return nil }
      guard abs(Self.turn(proof.yaw - last.proof.yaw, turned)) <= 0.05,
        abs(proof.pitch - last.proof.pitch - tilted) <= 0.05 else { return refuse(off) }
    }
    refused = 0
    agreed.append(seen)
    guard agreed.count >= 3, proof.pictureTime - agreed[0].proof.pictureTime >= 2 else { return nil }
    let limit = agreed.map(\.open).max()
    agreed.removeFirst(agreed.count - 1)
    against = nil
    confirmedAt = proof.pictureTime
    return limit
  }

  private mutating func refuse(_ distance: Double) -> Double? {
    agreed.removeAll()
    confirmedAt = -.infinity
    refused += 1
    if refused >= 2 { against = distance }
    return nil
  }
}

/// What a lasting draught takes out of the hold: the slow sum of the distance
/// to the place. Kept only while proofs confirm the place. When the air stops
/// it still pushes 2/e seconds further with the hold's gain of 1/s, 11 cm at
/// the cap. The stopping distance and the margins proved for every step of the
/// hold are wider than that. With the margins closed it is not used at all.
struct SlowSum: Sendable {
  static let cap = 0.15, gain = 0.25
  private(set) var speed = SIMD3<Double>.zero
  private var last: (time: Double, position: SIMD3<Double>)?
  private var usedAt = -Double.infinity

  mutating func clear() { self = SlowSum() }
  mutating func used(at time: Double) { usedAt = time }
  /// Back is the way to the place. Away from the place by more than the fix
  /// can be wrong starts it. Nothing collects while nothing may steer.
  mutating func add(_ time: Double, _ p: SIMD3<Double>, back: SIMD3<Double>, noise: Double, confirmed: Bool) {
    let old = last
    last = (time, p)
    guard confirmed, let old, time - old.time <= 0.3,
      hypot(p.x - old.position.x, p.z - old.position.z) <= 0.05 + 0.5 * (time - old.time) else {
      speed = .zero
      return
    }
    guard time > old.time else { return }
    if speed != .zero, time - usedAt > 0.5 { speed = .zero; return }
    if speed == .zero {
      guard (back * back).sum().squareRoot() > noise else { return }
      usedAt = time
    }
    speed += SIMD3(back.x, 0, back.z) * (Self.gain * (time - old.time))
    let size = (speed * speed).sum().squareRoot()
    if size > Self.cap { speed *= Self.cap / size }
  }
}

/// A slow look up and down while the place is doubted and the camera still
/// holds on to it: 17 degrees at 8 degrees a second, three times, then a rest
/// unless the proofs come. It is the only change of view that moves no aircraft.
struct PlaceScan: Sendable {
  static let depth = 0.3
  private var start: Double?

  mutating func pitch(at time: Double, wanted: Bool, answered: Bool, rate: Double) -> Double? {
    guard wanted else { start = nil; return nil }
    let begun = start ?? time
    start = begun
    let half = Self.depth / rate
    let phase = (time - begun).truncatingRemainder(dividingBy: 30)
    guard answered || phase < 6 * half else { return 0 }
    let x = phase.truncatingRemainder(dividingBy: 2 * half)
    return -rate * (x <= half ? x : 2 * half - x)
  }
}

/// Steering the controller never confirmed. Any part may have moved a still
/// aircraft under a sliding camera while the rest answered a real draught, so
/// opposite directions never cancel. Charged for the whole flight.
struct BlindSteering: Sendable {
  private var plus = SIMD3<Double>.zero
  private var minus = SIMD3<Double>.zero
  private var log = [(time: Double, plus: SIMD3<Double>, minus: SIMD3<Double>)]()
  /// What no proof takes off again.
  private var kept = (plus: SIMD3<Double>.zero, minus: SIMD3<Double>.zero)

  /// What was charged up to now, kept for the time a search may take.
  mutating func mark(_ time: Double) {
    log.append((time, plus, minus))
    log.removeAll { $0.time < time - 4 }
  }
  mutating func add(_ step: SIMD3<Double>) {
    plus += pointwiseMax(step, .zero)
    minus += pointwiseMax(-step, .zero)
  }
  mutating func keep(_ step: SIMD3<Double>) {
    kept.plus += pointwiseMax(step, .zero)
    kept.minus += pointwiseMax(-step, .zero)
  }
  /// Furthest the aircraft can be from where the camera puts it.
  var most: Double { pointwiseMax(plus + kept.plus, minus + kept.minus).length }
  /// Independent proofs of the place leave only this much open of what was
  /// charged before their picture. Steering since then stays charged in full.
  mutating func cover(_ limit: Double, until picture: Double) {
    guard let old = log.last(where: { $0.time <= picture }) ?? log.first else { return }
    let before = pointwiseMax(old.plus, old.minus).length
    guard before > limit else { return }
    let paid = (plus: old.plus * (1 - limit / before), minus: old.minus * (1 - limit / before))
    (plus, minus) = (plus - paid.plus, minus - paid.minus)
    log = log.filter { $0.time >= old.time }.map { ($0.time, $0.plus - paid.plus, $0.minus - paid.minus) }
  }
  func most(adding step: SIMD3<Double>) -> Double {
    var next = self
    next.add(step)
    return next.most
  }
}

/// How far the controller itself says the aircraft was carried from its place.
/// Each metre pays for one metre of steering back, whenever that happens. The
/// rest answers only the camera, and a sliding camera looks the same. Standing
/// still against our own steering is no proof of a wind and pays nothing.
struct SeenDrift: Sendable {
  /// A camera that slides while the air swings, or a controller with a
  /// standing error, would pay again and again. So one place pays this much.
  static let limit = 0.2
  private var out = SIMD3<Double>.zero
  private(set) var paid = 0.0

  /// While steering, only metres away from the place count, and the air that
  /// brings it back faster than the steering takes them off again.
  mutating func add(_ step: SIMD3<Double>, against own: SIMD3<Double>) {
    let step = SIMD3(step.x, 0, step.z)
    guard own != .zero else { out += step; return }
    let away = own / -own.length, k = (step * away).sum()
    out += away * max(k > 0 ? k : min(0, k + own.length), min(0, -(out * away).sum()))
  }
  /// Is part of this way back paid for? Never more than the camera shows.
  mutating func owes(_ back: SIMD3<Double>) -> Bool {
    if out.length > back.length { out *= back.length / out.length }
    return paid < Self.limit && -(out * back).sum() > 1e-9
  }
  /// Spend it on this step. Returns what nothing has paid for.
  mutating func pay(_ step: SIMD3<Double>) -> SIMD3<Double> {
    let length = step.length
    guard length > 0 else { return .zero }
    let free = min(length, Self.limit - paid, max(0, -(out * step).sum() / length))
    paid += free
    out += step * (free / length)
    return step * (1 - free / length)
  }
}

/// Where the aircraft itself has been in the last ten seconds. A hold starts
/// to steer at about 5 cm, which the slowest drift of 0.5 cm/s takes ten
/// seconds to reach. Older air may have a person in it that no camera saw.
struct FlownAir: Sendable {
  private var places = [(time: Double, position: SIMD3<Double>)]()

  mutating func add(_ time: Double, _ p: SIMD3<Double>) {
    guard time > (places.last?.time ?? -.infinity) else { return }
    places.append((time, p))
    places.removeAll { $0.time < time - 10 }
  }
  /// Every point of the way lies within 6 cm of a place the body was in.
  func covers(from a: SIMD3<Double>, to b: SIMD3<Double>, at now: Double) -> Bool {
    let steps = max(1, Int(((b - a).length / 0.02).rounded(.up)))
    return (0...steps).allSatisfy { i in
      let q = a + (b - a) * (Double(i) / Double(steps))
      return places.contains {
        now - $0.time <= 10 && hypot($0.position.x - q.x, $0.position.z - q.z) <= 0.06
          && abs($0.position.y - q.y) <= 0.1
      }
    }
  }
}

/// Two climbs per flight for the pad look, 15 s each. A sinking hover or a
/// wish that comes and goes must not pump the aircraft up again and again.
private struct PadClimbs: Sendable {
  private var count = 0
  private var started: Double?
  private var last = -Double.infinity

  func allowed(at time: Double) -> Bool {
    guard let started, time - last <= 1 else { return count < 2 }
    return time - started <= 15
  }
  mutating func rose(at time: Double) {
    if started == nil || time - last > 1 {
      started = time
      count += 1
    }
    last = time
  }
  mutating func arrived() { started = nil }
}

/// One look at the pad while a landing waits for proof or a person. Keep the
/// view it came with for one firm second, tilt slowly, look for a second, then
/// stay level. A loss on the way down spends the look: starting over after
/// every short gap is what made the camera nod and lose the place again.
private struct PadWait: Sendable {
  private let start: Double
  private let origin: SIMD3<Double>
  private let pitch: Double
  private var tilting: Double?
  private var seen: Double?
  private var done = false
  private var level = false

  init(from time: Double, at p: SIMD3<Double>, pitch: Double) {
    start = time
    origin = p
    self.pitch = pitch
  }
  func left(_ p: SIMD3<Double>) -> Bool { hypot(p.x - origin.x, p.z - origin.z) > 0.4 }
  mutating func interrupted() {
    if tilting != nil { done = true }
    level = true
  }
  mutating func look(_ now: Double, held since: Double, goal: Double, steep: Bool) -> Double {
    if done { return 0 }
    let from = level ? 0 : pitch
    let firm = max(since, start) + FlightGuardCore.firmSeconds
    guard now >= firm else { return from }
    tilting = tilting ?? now
    let target = max(goal, from - FlightGuardCore.tiltRate * (now - firm))
    if target <= goal, steep {
      seen = seen ?? now
      if now - (seen ?? now) >= 1 { done = true }
    }
    return target
  }
}

/// Three one-second exposures per pad visit, two seconds between looks
/// for wall tracking. Save two attempts for the final landing request.
private struct PadLooks: Sendable {
  private(set) var started: Double?
  private var origin: SIMD3<Double>?
  private var count = 0

  mutating func request(time: Double, position: SIMD3<Double>, final: Bool) -> Bool {
    if let origin, hypot(position.x - origin.x, position.z - origin.z) > 0.4 {
      self = PadLooks()
    }
    if let started {
      let elapsed = time - started
      if elapsed < 1 { return true }
      if elapsed < 3 { return false }
    }
    guard count < (final ? 3 : 1) else { return false }
    origin = origin ?? position
    count += 1
    started = time
    return true
  }
}

/// Integrate signed velocities in the original FC grid. Each endpoint
/// admits half a count plus bias and noise. A positive common gain cannot
/// change whether an interval contains zero. No credit across packet gaps.
private struct NetMotion: Sendable {
  private struct Sample: Sendable {
    let time: Double
    let sum, position: SIMD3<Double>
  }
  private var samples = [Sample]()

  mutating func read(_ t: Telemetry, window: Double, position: SIMD3<Double>? = nil)
    -> SIMD3<Double>? {
    guard let v = t.velocity, v.valid, let yaw = t.attitude?.y, yaw.isFinite else {
      samples.removeAll()
      return nil
    }
    let time = t.receivedAt
    let dt = time - (samples.last?.time ?? time)
    if dt == 0 && !samples.isEmpty { return nil }
    if !(0...0.2).contains(dt) { samples.removeAll() }
    let sum = samples.last.map { $0.sum + v.yawed(yaw) * dt } ?? .zero
    samples.append(Sample(time: time, sum: sum, position: position ?? .zero))
    while samples.count > 1 && samples[1].time <= time - window { samples.removeFirst() }
    guard samples.count <= 512 else { samples.removeAll(); return nil }
    let first = samples[0]
    let elapsed = time - first.time
    guard elapsed >= window - 1e-6 else { return nil }
    var delta = sum - first.sum
    delta.y = 0
    let tolerance = (0.05 + 0.025 + 0.015) * elapsed + 1e-9
    guard max(abs(delta.x), abs(delta.z)) > tolerance else { return nil }
    if let position {
      let visual = position - first.position
      guard hypot(visual.x, visual.z) > tolerance else { return nil }
    }
    return delta / delta.length
  }
}

private struct CameraOutage: Sendable {
  /// Seconds after the proved hold expires. SIMULATION ONLY, chosen by the
  /// project coordinator. Before any real flight ask the owner, with numbers
  /// measured on the real drone. Hardware stays locked on bench key hold-time.
  static let graceSeconds: Double = 5
  private(set) var expired: Double?
  /// Overrun carried through flickers. Only proved seconds pay it back.
  private var spent = 0.0
  private var paid = -Double.infinity
  private var motion = NetMotion()
  private var braked = false

  /// A stable stretch proves the place. Pay back at most its own length,
  /// and nothing where even the proved place leaves no clear air.
  mutating func proved(from start: Double, to time: Double, room: Bool) {
    if let expired { spent += max(0, start - expired) }
    expired = nil
    motion = NetMotion()
    braked = false
    if room { spent = max(0, spent - max(0, time - max(start, paid))) }
    paid = time
  }

  /// A doubted fix keeps the hold current but pays nothing back.
  mutating func doubted(at time: Double) {
    if let expired { spent += max(0, time - expired) }
    expired = nil
  }

  mutating func due(now: Double, telemetry: Telemetry, proof: HoldProof?,
    profile: DroneProfile, space: any FreeSpace, area: MissionGuard, sure: Bool) -> Bool {
    if expired == nil && proof?.fits(now: now, profile: profile, current: space, area: area) != true {
      // A late tick must not buy five new seconds. Locate the first
      // failed sweep using the peak speed and both maps.
      if let proof {
        var lo = proof.time, hi = now
        for _ in 0..<16 {
          let mid = (lo + hi) / 2
          if proof.fits(now: mid, profile: profile, current: space, area: area) {
            lo = mid
          } else { hi = mid }
        }
        expired = lo
      } else { expired = now }
    }
    if let expired, spent + now - expired >= Self.graceSeconds { return true }
    // Our own last command may still be braking. Its travel is already in
    // the proved hold and is no evidence of a draught.
    if !braked {
      let brake = profile.fullStick?.braking ?? 0
      guard let proof, brake > 0 else { braked = true; return false }
      braked = now - proof.time >= (proof.command > 0 ? 0.35 + proof.command / brake : 0)
      guard braked else { return false }
    }
    return motion.read(telemetry, window: 2) != nil && sure
  }
}

/// What carries the aircraft besides its own commands, from the places the
/// camera put it at in the last 20 seconds, through any number of losses.
struct ProvedDrift: Sendable {
  /// Own travel as commanded 0, 0.05 ... 2 s before the picture.
  private typealias Own = [(steered: SIMD3<Double>, asked: SIMD3<Double>)]
  private var places = [(time: Double, position: SIMD3<Double>, error: Double, own: Own, reach: Double)]()
  private var clock = 0.0, steered = SIMD3<Double>.zero, asked = SIMD3<Double>.zero
  private var trail = [(time: 0.0, steered: SIMD3<Double>.zero, asked: SIMD3<Double>.zero, speed: 0.0)]
  /// The braking every stopping distance counts with.
  var braking = 0.6
  /// Commanded velocity in the world, and whether it only leans on the wind.
  var command = SIMD3<Double>.zero
  var leaning = false
  var last: (time: Double, position: SIMD3<Double>, error: Double)? {
    places.last.map { ($0.time, $0.position, $0.error) }
  }

  mutating func steered(_ dt: Double) {
    guard dt > 0 else { return }
    if leaning { steered += command * dt } else { asked += command * dt }
    clock += dt
    trail.append((clock, steered, asked, command.length))
    trail.removeAll { $0.time < clock - 3 }
  }
  private func own(_ back: Double) -> (steered: SIMD3<Double>, asked: SIMD3<Double>) {
    let at = clock - back
    guard let i = trail.lastIndex(where: { $0.time <= at }) else { return (trail[0].steered, trail[0].asked) }
    guard i + 1 < trail.count else { return (trail[i].steered, trail[i].asked) }
    let (a, b) = (trail[i], trail[i + 1]), part = (at - a.time) / (b.time - a.time)
    return (a.steered + (b.steered - a.steered) * part, a.asked + (b.asked - a.asked) * part)
  }
  /// The camera leapt by this, known as well as a second of readings tells.
  mutating func shift(_ jump: SIMD3<Double>) {
    places = places.map { ($0.time, $0.position + jump, $0.error + 0.07, $0.own, $0.reach) }
  }
  /// `age` is how old the picture is that gave the place.
  mutating func add(_ time: Double, _ p: SIMD3<Double>, error: Double, age: Double = 0) {
    guard time > (places.last?.time ?? -.infinity) else { return }
    // Five places a second are enough, but the newest always counts.
    if places.count > 1, time - places[places.count - 2].time < 0.2 { places.removeLast() }
    // It coasts no longer than the guard's own stop from the fastest command.
    // What moves it after that is wind.
    let fastest = trail.map(\.speed).max() ?? 0
    places.append((time, p, error, (0...40).map { own(max(0, age) + Double($0) * 0.05) },
      0.35 + fastest / (2 * max(0.1, braking))))
    places.removeAll { $0.time < time - 20 }
  }
  /// Fastest steady speed on each axis that fits the places, newest first,
  /// with both stated errors, the 9 % scale error of a command and the time
  /// until it takes effect, the same at both places. So a single refused step
  /// in flight is no stop, and no number of them adds up: only the two ends
  /// count. A planned step may have gone any part of its way.
  /// A pair that cannot fit ends the search: the wind was another one then.
  /// The pair that proves the most drift sets the bound, because an older calm
  /// may fit too and would hide a wind that has just begun. Zero unless the
  /// errors cannot explain the travel.
  var drift: SIMD3<Double> { speed(steps: false) }
  /// The same in flight, where the steps are under way: they count as flown,
  /// within the scale error. What is left over is the wind.
  var pushed: SIMD3<Double> { speed(steps: true) }
  private func speed(steps: Bool) -> SIMD3<Double> {
    guard let last = places.last else { return .zero }
    var out = SIMD3<Double>.zero
    for i in [0, 2] {
      var lo = -Double.infinity, hi = Double.infinity, sure = 0.0
      for old in places.dropLast().reversed() {
        let dt = last.time - old.time
        var least = Double.infinity, most = -Double.infinity, leant = 0.0
        let reach = Int((max(last.reach, old.reach) / 0.05).rounded(.up))
        for (new, was) in zip(last.own, old.own).prefix(reach + 1) {
          let step = steps ? 0 : new.asked[i] - was.asked[i]
          let own = new.steered[i] - was.steered[i] + (steps ? new.asked[i] - was.asked[i] : 0)
          (least, most) = (min(least, own + min(0, step)), max(most, own + max(0, step)))
          leant = max(leant, abs(own))
        }
        let net = last.position[i] - old.position[i], error = last.error + old.error + 0.09 * leant
        let a = (net - most - error) / dt, b = (net - least + error) / dt
        if a > hi || b < lo { break }
        (lo, hi) = (max(lo, a), min(hi, b))
        if max(lo, -hi) > sure { (sure, out[i]) = (max(lo, -hi), lo > 0 ? hi : lo) }
      }
    }
    return out
  }
}

/// Immutable sortie geometry at the last reliable exposure. A later map or
/// area change can veto a hold, never buy extra time after losing the camera.
struct HoldProof: Sendable {
  let time, height: Double
  let position: SIMD3<Double>
  let error: Double
  var speed: Double
  var command: Double
  /// Height the two sensors disagree by while motion stays permitted.
  let gap: Double
  /// A refused sideways miss. Height has its own witness.
  let side: Double
  let map: any FreeSpace
  let boundary: MissionGuard

  func box(_ radius: Double) -> SIMD3<Double> { SIMD3(radius + side, radius + gap, radius + side) }

  // Assumed simulation height controller. With no fix issue only a
  // correction towards the anchor, through a previously clear vertical
  // interval. Include two 14 cm errors and limit the full stopping path.
  func heightHold(_ h: Double, velocity: Double, error: Double, profile: DroneProfile,
    full: StickCalibration, brake: Double, current: any FreeSpace, area: MissionGuard) -> Double {
    let delta = h - height
    let room = abs(delta) - 2 * error
    guard room > 0, full.up > 0, brake > 0 else { return 0 }
    let unit = SIMD3<Double>(0, delta > 0 ? 1 : -1, 0)
    let pace = min(0.25, profile.speedCap, full.up, room)
    let closing = max(pace, -velocity * unit.y)
    guard closing * (0.35 + closing / (2 * brake)) <= room else { return 0 }
    let distance = abs(delta) + 2 * error
    let end = position + unit * distance
    let box = self.box(profile.halfExtents.length + 0.08 + self.error)
    guard boundary.allows(position, end, box: box), area.allows(position, end, box: box)
    else { return 0 }
    for space in [map, current] {
      guard let ceiling = space.ceiling, max(position.y, end.y) + box.y < ceiling,
        space.speedLimit(at: end, along: -unit) >= pace,
        space.freeTravel(from: position, along: unit, halfExtents: box, limit: distance) == distance
      else { return 0 }
    }
    return -unit.y * pace / full.up
  }

  mutating func observe(_ velocity: SIMD3<Double>) {
    // Receiver rounds world axes before yaw rotation. Bound the error
    // norm in any frame. Simulated residuals and scale from Readings.
    speed = max(speed, (velocity.length + sqrt(3) * (0.05 + 0.025 + 0.015)) / 0.91)
  }

  private func growth(_ now: Double, _ profile: DroneProfile) -> Double {
    guard let brake = profile.fullStick?.braking, brake > 0 else { return .infinity }
    let dt = now - time
    let coast = command * min(dt, 0.35 + command / (2 * brake))
    return (speed + max(0.45, profile.wind)) * dt + coast
  }

  /// Is this fix tighter than what the hold now assumes, and inside it?
  func contains(_ pose: PoseEstimate, bound: Double, now: Double, profile: DroneProfile) -> Bool {
    guard let p = pose.body?.position else { return false }
    let assumed = error + side + growth(now, profile)
    return bound <= assumed && (p - position).length <= assumed + bound
  }

  func fits(now: Double, profile: DroneProfile, current: any FreeSpace, area: MissionGuard) -> Bool {
    let dt = now - time
    let spread = growth(now, profile)
    let paid: Double = error + spread
    let radius: Double = profile.halfExtents.length + 0.08 + paid
    let box = self.box(radius)
    guard dt >= 0, box.valid, boundary.allows(position, position, box: box),
      area.allows(position, position, box: box) else { return false }
    for space in [map, current] {
      guard let ceiling = space.ceiling, position.y + box.y + 0.001 < ceiling,
        space.freeTravel(from: position, along: [0,1,0], halfExtents: box, limit: 0.001) == 0.001
      else { return false }
    }
    return true
  }
}

private extension FreeSpace {
  func provesLanding(_ position: SIMD3<Double>, radius: Double, now: Double) -> Bool {
    guard radius.isFinite,
      case .clear(let y, let seen) = landingShaft(at: position, halfExtents: SIMD3(repeating: radius))
    else { return false }
    return (0...0.5).contains(now - seen) && seen >= 0 && (0...100).contains(position.y - y)
  }
}

/// A low confirmation can use only the original successful comparison.
/// Bound the lateral path independently of the current tracked offset.
/// No new LAND, automatic force, or renewal of the exposure time.
private struct DescentProof: Sendable {
  let view: LandingView
  var last: Double
  var drift = 0.0

  mutating func update(now: Double, position p: SIMD3<Double>, speed: SIMD3<Double>,
    radius: Double, launch: Double, shaft: LandingShaft) -> Bool {
    guard (0...4).contains(now - view.time), (0...0.5).contains(now - last) else { return false }
    switch shaft {
    case .blocked, .unknown: return false
    case .clear(let y, let seen):
      guard abs(y - view.surface.centre.y) <= view.surface.error + view.surface.relief,
        seen >= 0, (0...0.5).contains(now - seen) else { return false }
    }
    drift += (now - last) * (hypot(speed.x, speed.z) + hypot(0.05, 0.05))
    last = now
    return view.covers(p, radius: radius, since: launch)
      && view.covers(view.camera.position, radius: radius + drift, since: launch)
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
  private var radius = 0.0
  private var integratedError = 0.0
  private var anchorTime = 0.0
  private var total = SIMD3<Double>.zero
  private var stood = SIMD3<Double>(repeating: .infinity)
  private var stoodAt = SIMD3<Double>.zero
  /// The refused camera reports no travel of its own.
  private(set) var still = false
  /// How far a refused fix lies from the controller path, and since when,
  /// while the full reading error could still explain it. Never motion.
  private(set) var miss: (distance: Double, seconds: Double)?

  /// The running fixes of the last seconds beside the controller's own path.
  private var log = [(time: Double, pose: PoseEstimate, total: SIMD3<Double>, error: Double)]()
  private var errorTotal = 0.0

  /// The offset of a refused camera while it stays the same: since when, and
  /// what it was then. The full offset once that lasted five seconds.
  private var trial: (since: Double, offset: SIMD3<Double>)?
  private(set) var settled: SIMD3<Double>?
  /// The offset of a refused camera that grew by more than 7 cm in a second.
  /// Over a quarter second honest sway would stay out of it, but so would a
  /// camera that slides 8 to 16 cm/s to a twin of its place, and that hit the
  /// wall. So a sway of 6 cm/s in a small room may end in an early landing.
  private(set) var leap: (time: Double, gap: SIMD3<Double>)?
  /// It leapt, or came back, with this fix.
  private(set) var leapt = false
  /// How far, as the last second showed it.
  private(set) var jump = SIMD3<Double>.zero
  /// A leap that agrees with the controller and was never seen to come back.
  private(set) var owed: SIMD3<Double>?
  /// Camera minus controller over the last second, at every fix whose timing
  /// is good enough to tell. The last one before a silence stays.
  private var offsets = [(time: Double, offset: SIMD3<Double>, slack: Double, total: SIMD3<Double>)]()
  /// The controller's own way sideways since lift-off, where no stick acts,
  /// and how far its readings may be off. Nil once packets were missing.
  private var lifted: (path: SIMD3<Double>, error: Double)?
  /// How wrong the first place in the air may be after a climb that drifted.
  private(set) var started: Double?
  /// How far from the pad that first place is.
  private(set) var carried: Double?

  mutating func climb(at time: Double, packet: PacketSpeed?, offset: Double?, readings: ReadingBounds) {
    guard reference == nil, let packet, let offset else { return }
    let world = packet.centre.yawed(offset), now = SIMD3(world.x, 0, world.z)
    // Rounding, offset and scale of every packet. No stick changes the speed.
    let error = packet.horizontalError(angle: readings.angleError) - packet.growth, elapsed = time - last
    if !last.isFinite { lifted = (.zero, 0) }
    else if elapsed < 0 || elapsed > 0.5 { lifted = nil }
    else if let old = lifted {
      lifted = (old.path + (now + speed) * (0.5 * elapsed), old.error + elapsed * (radius + error) / 2)
    }
    (last, speed, radius) = (time, now, error)
  }

  mutating func restart(_ pose: PoseEstimate) {
    guard reference != nil, let p = pose.body?.position else { return }
    reference = pose
    anchorTime = last
    travelled = 0
    integratedError = 0
    anchor = SIMD3(p.x, 0, p.z)
    position = anchor
    stood = p
    stoodAt = total
    rejected = false
    (trial, settled, leap) = (nil, nil, nil)
    offsets = []
  }

  /// Only for enough independent place proofs. The same check starts over at
  /// the fix they confirmed. What came after it is still to be checked.
  mutating func renew(from picture: Double) {
    guard reference != nil, let old = log.last(where: { $0.time <= picture + 0.06 }),
      let p = old.pose.body?.position else { return }
    reference = old.pose
    anchorTime = old.time
    anchor = SIMD3(p.x, 0, p.z)
    position = anchor + total - old.total
    travelled = (total - old.total).length
    integratedError = errorTotal - old.error
    stood = p
    stoodAt = old.total
    rejected = false
    if leap != nil { offsets = [] }
    leap = nil
  }

  mutating func check(_ pose: PoseEstimate, at time: Double, packet: PacketSpeed?,
    offset: Double?, launch: SIMD3<Double>?, candidate: Bool,
    readings: ReadingBounds, profile: DroneProfile) -> Bool
  {
    (leapt, owed, started, carried) = (false, nil, nil, nil)
    guard let offset, let packet, time >= last else { return false }
    if last.isFinite { climb(at: time, packet: packet, offset: offset, readings: readings) }
    still = false
    miss = nil
    settled = nil
    let begun = trial
    trial = nil
    let world = packet.centre.yawed(offset)
    let groundSpeed = SIMD3(world.x, 0, world.z)
    let error = packet.horizontalError(angle: readings.angleError)
    let elapsed = time - last
    let change = (groundSpeed - speed).length
    if reference != nil {
      let displacement = (groundSpeed + speed) * (0.5 * elapsed)
      // Integrate the interval as well as its signed centre. Either endpoint
      // can change by at most change(dt) between samples.
      let spread = elapsed * ((radius + error) / 2 + readings.change(elapsed, profile))
      integratedError += spread
      errorTotal += spread
      position += displacement
      total += displacement
      travelled += displacement.length
    }
    last = time
    speed = groundSpeed
    radius = error
    guard candidate, let p = pose.body?.position, p.valid,
      abs(time - pose.time) <= 0.5 else { return false }
    log.append((pose.time, pose, total, errorTotal))
    log.removeAll { $0.time < pose.time - 4 }
    // A sway passes its old place again and again. A dead camera stays
    // within 5 cm while the controller goes on for 15.
    if hypot(p.x - stood.x, p.z - stood.z) >= 0.05 {
      stood = p
      stoodAt = total
    }
    let aligned = SIMD3(p.x, 0, p.z) + groundSpeed * (last - pose.time)
    let lag = abs(last - pose.time)
    let alignmentError = lag * (error + readings.change(lag, profile))
    if let reference {
      let coarse = pose.source == .gps || reference.source == .gps
      let disagreement = (aligned - position).length
      let possible = integratedError + alignmentError
        + reference.positionBound(age: 0) + pose.positionBound(age: 0)
      // Separately retain the joined guard’s cumulative drift trip. An
      // ever-growing interval must not let a frozen reference walk away.
      let timing = abs(last - pose.time) + min(0.1, elapsed)
      let sparse = !coarse && !rejected && elapsed > 0.25 && change > 0.03 ? 0.5 : 0
      let tolerance = 0.03 + min(0.25, 3 * (pose.error + reference.error))
        + min(0.2, change * timing) + sparse
      // No allowance for a run of roundings. Under 5 cm/s the controller may
      // read zero for ever, so nothing here can tell a draught from a camera
      // that slides. Refuse at the joined guard's own tolerance.
      var grown = SIMD3<Double>.zero
      if let old = log.last(where: { $0.time <= pose.time - 1 }) ?? log.first,
        let from = old.pose.body?.position {
        grown = SIMD3(p.x - from.x, 0, p.z - from.z) - (total - old.total)
      }
      // A leap can land inside the tolerance, or in the allowance of a turn.
      // So growth counts at every fix. The stated scale and heading errors
      // explain a part of the way flown.
      let here = (time: pose.time, offset: aligned - total, slack: min(0.2, change * timing) + sparse, total: total)
      var leaping: SIMD3<Double>?, back = false
      if !coarse, here.slack <= 0.05 {
        let recent = offsets.last.map { pose.time - $0.time > 1 } == true ? offsets.suffix(1) : offsets[...]
        for old in recent {
          let way = here.total - old.total, more = here.offset - old.offset
          let honest = 0.07 * max(1, pose.time - old.time) + here.slack + old.slack
            + hypot(readings.scale, readings.angleError) * way.length
          if more.length > max(honest, leaping?.length ?? 0) { leaping = more }
          if let leap, (more + leap.gap).length <= tolerance { back = true }
        }
        offsets.append(here)
        offsets.removeAll { $0.time < pose.time - 1 }
      }
      if disagreement > tolerance {
        rejected = true
        if !coarse {
          if leap != nil || grown.length > 0.07 || leaping != nil {
            (leapt, jump) = (leap == nil, leaping ?? grown)
            // Real drift may shorten what is left of it. Keep the longest.
            let longest = [aligned - position, leap?.gap ?? grown, leaping ?? grown].max { $0.length < $1.length }
            leap = (leap?.time ?? pose.time, longest ?? grown)
          }
        }
        if !coarse, let from = reference.body?.position {
          still = hypot(p.x - from.x, p.z - from.z) < 0.05
            && hypot(total.x - stoodAt.x, total.z - stoodAt.z) >= 0.15
          if disagreement <= possible { miss = (disagreement, max(1, time - anchorTime)) }
          if !still, elapsed <= 0.5 {
            let now = aligned - position
            trial = begun.flatMap { (now - $0.offset).length <= tolerance ? $0 : nil } ?? (time, now)
            if let trial, time - trial.since >= 5 { settled = now }
          }
        }
        return false
      }
      if disagreement > possible || (coarse && elapsed > 0.5) {
        rejected = true
        return false
      }
      // Only a measured leap back ends it. Real drift that brings the refused
      // camera back into reach leaves all of it owed.
      if let gap = leap?.gap ?? leaping {
        if back { (leapt, jump) = (true, -gap) } else { (leapt, jump, owed) = (leap == nil, gap, gap) }
        leap = nil
        offsets = [here]
      }
      // Both sensors must report progress before refreshing the reference.
      // Otherwise slow drift or a frozen camera could reset the check every
      // half second without once accounting for the cumulative discrepancy.
      if pose.source == .gps {
        guard let v = pose.velocity else { return false }
        return hypot(v.x - groundSpeed.x, v.z - groundSpeed.z) <= 0.35
      }
      if travelled < 0.1 && sparse == 0 { return true }
      if (aligned - anchor).length < 0.1 || (pose.time - reference.time < 0.5 && sparse == 0) {
        return true
      }
    } else {
      // Automatic take-off was proved vertically over this launch pad. Do not
      // initialize a fresh coordinate frame from the first airborne answer.
      // A draught may have carried it the whole climb. The controller felt
      // that too, so its own way is added. But its rounding can hide as much
      // of a wrong place as it can explain. So the difference stays charged,
      // and that whole error too unless both say that it stayed over the pad.
      guard let launch, pose.source == .camera else { return false }
      let fixed = 0.1 + min(0.15, 3 * pose.error)
      // Its packets come up to the latency late. Take the middle of that.
      let late = lifted == nil ? .zero : groundSpeed * (readings.latency / 2)
      let path = (lifted?.path ?? .zero) + late, off = (lifted?.error ?? 0) + late.length
      let gap = SIMD3(p.x - launch.x, 0, p.z - launch.z) - path
      guard gap.length <= fixed + min(0.1, off) else { return false }
      carried = hypot(p.x - launch.x, p.z - launch.z)
      started = gap.length + (max(carried ?? 0, path.length) > fixed ? off : 0)
    }
    self.reference = pose
    anchorTime = time
    travelled = 0
    integratedError = alignmentError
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

extension SIMD4 where Scalar == Double {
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
  private var landingView: LandingView?
  private var homeRoute: FlightGuardCore.HomeRoute?
  private var pictureMark: UInt64?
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
    padPicture: FlightGuardCore.PadPicture = .notConnected, clock: (@Sendable () -> Double)? = nil)
  {
    manual = drone.profile.simulated && clock != nil
    let uptime: @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime }
    self.clock = manual ? (clock ?? uptime) : uptime
    self.drone = drone
    core = FlightGuardCore(profile: drone.profile, controls: controls, padPicture: padPicture)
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
    returnSeconds: Double? = nil, returnBudget: ReturnBudget = .noKnownWayHome,
    landingView: LandingView? = nil, homeRoute: FlightGuardCore.HomeRoute? = nil,
    pictureMark: UInt64? = nil)
  {
    guard !released else { return }
    permit?.revoke()
    // A queued mission update on resume must not erase a missed watchdog interval.
    if running && clock() - appAt >= 3 {
      (drone as? any MotionRevoking)?.revokeMotion()
      let overdue = decide(.none)
      schedule(overdue)
    }
    self.wish = wish
    self.pose = pose
    self.pictureAt = pictureAt
    self.space = space
    self.landingView = landingView
    self.homeRoute = homeRoute
    self.pictureMark = pictureMark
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
      returnBudget: returnBudget, landingView: landingView, homeRoute: homeRoute, pictureMark: pictureMark).action == .takeOff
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
  /// A person sees clear ground below. Lands here, never by force. Pressing
  /// again only renews it. See FlightGuardCore.OperatorCommand.groundClear.
  public func personSeesGroundClear() async { await interrupt(.groundClear) }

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
      returnBudget: returnBudget, landingView: landingView, homeRoute: homeRoute, pictureMark: pictureMark)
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

public extension CameraFrame {
  /// Fingerprint of the exact pixels, for `pictureMark`. Noise changes it in
  /// every live picture. A decoder repeating a frame does not.
  var mark: UInt64 {
    luma.reduce(0xcbf29ce484222325) { ($0 ^ UInt64($1)) &* 0x100000001b3 }
  }
}
