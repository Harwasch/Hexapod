import DroneKit
import DroneSimulated
import Foundation

@testable import DroneExplore

/// Read-only measurements after the live decision. No truth reaches the pilot.
final class DirectionLog {
  let folder: String
  var history: HoverHistory?
  let trace: RouteTrace?
  #if SORTIE_DRAUGHT
    private var previousPosition: P?
  #endif
  private let probeDrift = ProcessInfo.processInfo.environment["SORTIE_DRIFT_PROBE"] == "1"
  private var alreadyReturning = false
  let file, veto: FileHandle
  struct Geometry: Encodable {
    let layout: Int
    let thresholdZ: Double?
    let doorX: Double?
    let plan: UInt64?
  }
  let encoder = JSONEncoder()
  init?(_ directory: String, site: Site) throws {
    guard ProcessInfo.processInfo.environment["SORTIE_DIRECTION"] == "1" else { return nil }
    folder = directory
    trace = try RouteTrace(directory)
    let path = folder + "/ticks.jsonl"
    guard FileManager.default.createFile(atPath: path, contents: nil) else {
      throw DroneFailure.unsupported
    }
    file = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
    let vetoPath = folder + "/veto.jsonl"
    guard FileManager.default.createFile(atPath: vetoPath, contents: nil) else {
      throw DroneFailure.unsupported
    }
    veto = try FileHandle(forWritingTo: URL(fileURLWithPath: vetoPath))
    encoder.outputFormatting = .sortedKeys
    let geometry = Geometry(
      layout: site.world.home, thresholdZ: site.world.doorway?.z, doorX: site.world.doorway?.x,
      plan: site.lot.name == "Homes" && site.world.seed > 8 ? site.world.seed : nil)
    try encoder.encode(geometry).write(to: URL(fileURLWithPath: folder + "/site.json"))
  }

  // Block at a completed tick with the aircraft, pending frames, codec, tracker,
  // map, guard and RNGs intact. The next grant comes only inside a new slot.
  func checkpoint(_ tick: Int) throws {
    if tick % 10 != 0 { return }
    let pause = folder + "/pause"
    guard FileManager.default.fileExists(atPath: pause) else { return }
    try Data(String(tick).utf8).write(
      to: URL(fileURLWithPath: folder + "/waiting"), options: .atomic)
    guard readLine() == "resume", !FileManager.default.fileExists(atPath: pause) else {
      throw DroneFailure.refused("No slot")
    }
  }

  struct Tick: Encodable {
    let positionWarning = PositionNotice.warning
    var driftProbe: DriftProbe?
    var ceiling: String?
    var tourIndex: Int?
    var trueYaw: Double?
    #if SORTIE_DRAUGHT
      var draught, draughtDisplacement, movement: P?
      var contact: Bool?
    #endif
    let i: Int
    let n: Int?
    let flight: Telemetry.Flight
    let truth, rate: P
    let gap: Double
    let minimum, battery, budget: Double?
    let noProgress, waited, pitch, targetPitch: Double?
    let slowHistory: Bool?
    let speedLimit, maxFree, pairedTime: Double?
    let heightError, velocityError: Double?
    let estimate: P?
    let phase: FlightWish.Phase
    let wish: P
    let turn: Double
    let sticks: Sticks
    let goal: P?
    let request: String
    let settlingSeconds: Double?
    // Outer nil means this explorer predates the field. Publish JSON null
    // when it has the field but has not given a return reason yet.
    let returnReason: String??
    let candidateCounts: [String: Int]?
    let candidateTime: Double?
    let padWaitReason, searchReason, routeIssue: String?
    let visited, routeCount: Int?
    let arc: Double?
    let regroup: Bool
    let seeking, returning, pad, waiting, expired: Bool
    let time, stamp: Double
    let lock: Bool
    let visual, controller, paired: P?
    let confidence: Double
    let bound: Double?
    let action, reason: String
    let landing: Bool
    let descent: LandingAudit?
    let charge: DescentCharge?
    let help: String?
    let causes: [String]
    let crossed: Bool
    let half: P?
    let pictureLag, telemetryLag: Double?
    let shaft: PadAudit?
    let search: [SearchAudit]?
    let error, allowance: Double?
    let coarse, close, surface: Double
    let completedViews: Int?
    let pictureFlight: Telemetry.Flight?
    let pictureSpeed, clearance: Double?
    let cameraLock: Bool
    // Scoring only, after the live decision. The pilot never reads this log.
    let cameraPitch: Double?
    let cameraResidual: P?
    let exposureRotation, trackedRotation: SIMD4<Double>?
    let mapOnly, carriedProof: Bool?
    let homeLegs: Int?
    let routeStamp, viewTime: Double?
    let proofSince: Double?
    let twiceSeen: Int?
    let groundCheck: String?
    let visiblePad: [SIMD2<Double>]?
    let lastClearSquare: SIMD3<Double>?
    let minimumHeight, lastClearAge: Double?
  }
  // Mirror only inside explorer isolation. The comparison must also compile
  // against the pre-settling explorer. Absence of drift state is explicit.
  private func flag(_ mirror: Mirror, _ key: String) -> Bool {
    mirror.descendant(key) as? Bool ?? false
  }
  func append(
    _ input: GuardInputs, i: Int, n: Int?, state: SimulationState, wish: FlightWish,
    decision: FlightGuardCore.Decision, refusal: Refusal?, explorer: isolated DroneExplorer,
    ceiling: Ceiling?, tourIndex: Int?, tourReturning: Bool?,
    descent: LandingAudit?,
    charge: DescentCharge?,
    paired: Telemetry?, exposure: Exposure?, estimate: PoseEstimate?,
    pictureFlight: Telemetry.Flight?, coarse: Double, close: Double, surface: Double
  ) throws {
    let view = Mirror(reflecting: explorer)
    try trace?.record(i, input, wish, decision, refusal, view, explorer.currentReturnBudget)
    let drift = view.descendant("drift").map { Mirror(reflecting: $0) }
    let pose = input.pose
    let v = pose.velocity
    let fc = input.telemetry.velocity.flatMap { pose.body?.worldRate($0) }
    let s = decision.sticks
    let direction = wish.velocity.norm > 0 ? wish.velocity / wish.velocity.norm : P.zero
    let crossed =
      decision.reason == .explorer && (s.forward != 0 || s.right != 0 || s.up != 0)
      && [v, fc].compactMap { $0 }.contains {
        $0.norm > 0.03 && ($0 * direction).sum() < $0.norm * cos(0.1)
      }
    let p = state.truth.body.position
    var budget: Double?
    if case .seconds(let time) = input.budget, time.isFinite { budget = time }
    var search: [SearchAudit]?
    if flag(view, "returning"), !alreadyReturning, let paired, let map = input.map as? Volume,
      let position = pose.body?.position, let home = view.descendant("home") as? P,
      pose.usableLock, position.sane, home.sane
    {
      search = [false, true].compactMap {
        SearchAudit(map, input, paired: paired, position: position, home: home, slow: $0)
      }
    }
    alreadyReturning = flag(view, "returning")
    #if SORTIE_ROUTE || SORTIE_GROUND || SORTIE_OPENINGS
      let opticalPitch: Double? = asin(min(1, max(-1, state.truth.camera.worldRate([0, 0, -1]).y)))
    #else
      // Keep the pre-wiring control trace byte-identical.
      let opticalPitch: Double? = nil
    #endif
    var sample = Tick(
      i: i, n: n, flight: state.flight, truth: p, rate: state.truth.velocity,
      gap: state.truth.world.clearance(at: p, halfExtents: input.profile.halfExtents),
      minimum: state.minimumClearance.isFinite ? state.minimumClearance : nil,
      battery: input.telemetry.batteryPercent, budget: budget,
      noProgress: (view.descendant("sinceProgress") as? Double).map { input.now - $0 },
      waited: (drift?.descendant("waiting") as? Double).map { input.now - $0 },
      pitch: input.telemetry.gimbalPitch, targetPitch: wish.gimbalPitch,
      slowHistory: Mirror(reflecting: input.prior).descendant("slowHistory") as? Bool,
      speedLimit: refusal?.queriedSpeedLimit,
      maxFree: refusal?.provedRequest,
      pairedTime: paired?.receivedAt,
      heightError: refusal?.altitudeError,
      velocityError: pose.usableLock ? pose.velocityError : nil, estimate: pose.body?.position,
      phase: wish.phase, wish: wish.velocity, turn: wish.turn, sticks: s,
      goal: explorer.goalPosition,
      request: Refusal.request(wish, input.telemetry),
      settlingSeconds: view.descendant("settlingSeconds") as? Double,
      returnReason: view.descendant("returnReason").map { $0 as? String },
      candidateCounts: view.descendant("candidateCounts") as? [String: Int],
      candidateTime: view.descendant("candidateTime") as? Double,
      padWaitReason: view.descendant("padWaitReason") as? String,
      searchReason: view.descendant("searchReason") as? String,
      routeIssue: view.descendant("routeIssue") as? String,
      visited: (view.descendant("visited") as? [P])?.count,
      routeCount: (view.descendant("path") as? [P])?.count,
      arc: view.descendant("sweep") as? Double, regroup: flag(view, "regroup"),
      seeking: explorer.seekingLock,
      returning: tourReturning == true || flag(view, "returning")
        || (view.descendant("pass", "some", "returning") as? Bool == true),
      pad: flag(view, "inspectingPad"), waiting: (drift?.descendant("waiting") as? Double) != nil,
      expired: drift.map { flag($0, "expired") } ?? false,
      time: input.now, stamp: pose.time, lock: pose.usableLock, visual: v, controller: fc,
      paired: paired?.velocity.flatMap { pose.body?.worldRate($0) },
      confidence: pose.confidence, bound: pose.usableLock ? pose.positionBound(age: 0) : nil,
      action: String(describing: decision.action), reason: String(describing: decision.reason),
      landing: decision.landing, descent: descent, charge: charge,
      help: decision.helpReason.map { String(describing: $0) }, causes: refusal?.conditions ?? [],
      crossed: crossed, half: refusal?.sweeps.first?.half,
      pictureLag: exposure.map { input.now - $0.time },
      telemetryLag: exposure.flatMap { e in paired.map { $0.receivedAt - e.time } },
      shaft: flag(view, "inspectingPad") && estimate?.usableLock == true
        ? PadAudit(input, paired: paired) : nil,
      search: search,
      error: exposure.flatMap { e in estimate?.body.map { ($0.position - e.body.position).norm } },
      allowance: estimate.flatMap { $0.usableLock ? $0.positionBound(age: 0) : nil },
      coarse: coarse, close: close, surface: surface,
      completedViews: view.descendant("viewpoints") as? Int, pictureFlight: pictureFlight,
      pictureSpeed: exposure.map { hypot($0.velocity.x, $0.velocity.z) },
      clearance: exposure.map { $0.world.clearance(at: $0.body.position, halfExtents: .zero) },
      cameraLock: estimate?.source == .camera && estimate?.camera != nil,
      cameraPitch: opticalPitch,
      cameraResidual: input.mapOnly == nil
        ? nil : exposure.flatMap { e in estimate?.camera.map { $0.position - e.camera.position } },
      exposureRotation: input.mapOnly == nil ? nil : exposure?.camera.rotation,
      trackedRotation: input.mapOnly == nil ? nil : estimate?.camera?.rotation,
      mapOnly: input.mapOnly, carriedProof: input.carriedProof,
      homeLegs: input.homeLegs, routeStamp: input.routeStamp, viewTime: input.viewTime,
      proofSince: input.proofSince, twiceSeen: input.twiceSeen,
      groundCheck: input.groundCheck, visiblePad: input.visiblePad,
      lastClearSquare: input.lastClearSquare, minimumHeight: input.minimumHeight,
      lastClearAge: input.lastClearAge)
    #if SORTIE_DRAUGHT
      if let air = state.truth.world.residual {
        sample.draught = air.rate
        sample.draughtDisplacement = air.displacement
        sample.movement = p - (previousPosition ?? state.truth.world.launch.position)
        sample.contact = state.contact
        previousPosition = p
      }
    #endif
    if probeDrift && state.flight != .grounded {
      sample.driftProbe = DriftProbe(input, state: state, wish: wish, decision: decision)
    }
    sample.tourIndex = tourIndex
    if let ceiling {
      sample.ceiling = ceiling.label
      sample.trueYaw = state.truth.body.headingInMap
    }
    if decision.reason == .blocked && ceiling?.standIn != true {
      let row = try Veto(i, input, wish, refusal, history: history)
      var detail = try encoder.encode(row)
      detail.append(10)
      try veto.write(contentsOf: detail)
    }
    var data = try encoder.encode(sample)
    data.append(10)
    try file.write(contentsOf: data)
  }
}

/// Simulation diagnostics only. Read the state after the real decision
/// and ask independent copies of its prior state about a -X request.
/// These outputs never feed a stick, a tracker update or a map.
struct DriftProbe: Encodable {
  let contact, reproduced: Bool
  let yaw: Double
  let anchor, integral: P?
  let confirmed, offered, interrupted, outside, reentering, emergency, leaning, noRoom: Bool?
  let back: [Double]

  static func rates(_ wind: Double) -> [Double] {
    [0.05, 0.15, 0.20, wind]
  }

  init(_ input: GuardInputs, state: SimulationState, wish: FlightWish,
    decision: FlightGuardCore.Decision)
  {
    var copy = input.prior
    let replay = input.apply(&copy, wish)
    reproduced = replay.sticks == decision.sticks && replay.reason == decision.reason
      && replay.action == decision.action
    let view = Mirror(reflecting: copy)
    let places = view.descendant("places").map { Mirror(reflecting: $0) }
    let last = places?.descendant("confirmedAt") as? Double
    confirmed = last.map { input.now - $0 <= 10 }
    offered = places?.descendant("offered") as? Bool
    interrupted = view.descendant("cameraInterrupted") as? Bool
    emergency = view.descendant("emergency") as? Bool
    reentering = view.descendant("reentering") as? Bool
    leaning = view.descendant("leaning") as? Bool
    noRoom = view.descendant("noRoom") as? Bool
    outside = (view.descendant("outsideAt") as? Double) != nil
    anchor = view.descendant("hoverAt") as? P
    integral = view.descendant("slowSum", "speed") as? P
    contact = state.contact
    let body = state.truth.body
    yaw = body.headingInMap
    back = Self.rates(Trial.value("wind")).map { speed in
      let d = input.replay(FlightWish(phase: .explore, velocity: [-speed, 0, 0]))
      return body.worldRate([d.sticks.right, 0, -d.sticks.forward]).x
    }
  }
}

/// At the paired picture time, repeat the explorer's stationary query
/// against the same immutable map. Count necessary support conditions
/// separately. Even a complete grid does not authorize descent.
struct PadAudit: Encodable {
  let half: Double
  let result: String
  let fits, plane, updated: Bool
  var columns = 0, missing = 0, sparse = 0, uncertain = 0, old = 0, ready = 0
  var worst: Double = 0

  init?(_ input: GuardInputs, paired: Telemetry?) {
    guard let paired, let position = input.pose.body?.position, input.pose.usableLock,
      input.pose.source == .camera, let map = input.map as? Volume
    else { return nil }
    let profile = input.profile
    let margin =
      0.08
      + input.pose.sweepBound(
        age: input.now - min(input.pose.time, paired.receivedAt), speed: 0,
        braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    self.init(map, at: position, half: profile.halfExtents.norm + margin, time: input.pose.time)
  }

  init?(_ map: Volume, at p: P, half: Double, time: Double) {
    guard p.sane, (0...2).contains(half), time.isFinite else { return nil }
    self.half = half
    let h = P(repeating: half)
    updated = map.observation == time
    fits = map.fits(p, h, checkBelow: false)
    plane = map.ground(at: p.flat) != nil
    switch map.landingShaft(at: p, halfExtents: h) {
    case .clear: result = "clear"
    case .blocked: result = "blocked"
    case .unknown: result = "unknown"
    }
    let lo = Key(p - h)
    let hi = Key(p + h)
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        columns += 1
        guard let s = map.support[Key(x, 0, z)], s.seen >= 0 else {
          missing += 1
          continue
        }
        worst = max(worst, s.error)
        if s.count < 2 {
          sparse += 1
        } else if s.error > 0.05 {
          uncertain += 1
        } else if map.observation - s.seen > 0.4 {
          old += 1
        } else {
          ready += 1
        }
      }
    }
  }
}

/// Necessary conditions at entry to a local return. This does not infer
/// the trigger from an empty search if the explorer returned for safety.
struct SearchAudit: Encodable {
  let half: P
  let fits: Bool
  let reachable: Int
  let capture, rangeError: Double
  var precise = 0
  var minimum: Double?

  init?(
    _ map: Volume, _ input: GuardInputs, paired: Telemetry, position: P, home: P, slow: Bool
  ) {
    let profile = input.profile
    let age = input.now - min(input.pose.time, paired.receivedAt)
    let bound = input.pose.sweepBound(
      age: slow ? age : max(0.16, age), speed: slow ? 0.05 : 0.1,
      braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    guard bound.isFinite, (0...0.5).contains(age) else { return nil }
    let h = profile.halfExtents
    let radius = hypot(h.x, h.z)
    half = P(radius, h.y, radius) + 0.08 + bound
    fits = map.fits(position, half, checkBelow: false)
    let routes = Routes(map: map, box: half, from: position, home: home)
    reachable = routes.nodes.count
    capture = map.captureBound
    rangeError = map.rangeError
    for node in routes.nodes {
      let p = routes.point(node)
      let floor = map.terrain[Key(p).column] ?? map.padHeight
      let uncertainty = (p.y - floor) * 5 * rangeError + capture
      if uncertainty <= 2 * Key.size { precise += 1 }
      minimum = min(minimum ?? uncertainty, uncertainty)
    }
  }
}

/// A landing wish may still divert. Only a latched reason in the live
/// core commits to descent. Record its cause separately from any later
/// safety override. This observer never provides LandingView or a command.
struct LandingAudit: Encodable {
  let latch, overrideReason: String?
  let evidence: String
  let shaftAge: Double?
  let reserveReached: Bool?
  let applied: Bool

  init?(
    _ input: GuardInputs, after: FlightGuardCore, decision: FlightGuardCore.Decision,
    shaftAge: Double?, applied: Bool
  ) {
    guard decision.landing else { return nil }
    self.applied = applied
    let core = Mirror(reflecting: after)
    let reason = core.descendant("landing", "some") as? FlightGuardCore.Reason
    latch = reason.map { String(describing: $0) }
    let now = input.now
    let reserve = max(15, input.profile.flightSeconds * 0.2)
    let remaining = core.descendant("exhaustion") as? Double
    let emergency = core.descendant("emergency") as? Bool
    reserveReached = remaining.map {
      emergency == nil ? $0 - now <= reserve : $0 <= now + reserve
    }
    let t = input.telemetry
    if emergency == true {
      if t.confirmationRequestedAt != nil || t.flight == .landing || t.landingDemanded
        || t.batteryCritical || t.landingReason != nil
      {
        overrideReason = "aircraft"
      } else if reserveReached == true {
        overrideReason = "reserve"
      } else if !(0..<3).contains(now - input.appAt) {
        overrideReason = "silent"
      } else if let lost = core.descendant("lostSince", "some") as? Double, now - lost >= 2 {
        overrideReason = "stale"
      } else {
        overrideReason = "unknown"
      }
    } else {
      overrideReason = nil
    }
    // Corroborate a positive decision with the shaft actually queried
    // during identical guard replay. A clear-looking map alone cannot
    // prove the landing. The stricter guard also requires a live view.
    self.shaftAge = shaftAge
    if input.command == .landHere {
      evidence = "person"
    } else if input.carriedProof == true {
      evidence = "carried proof"
    } else if input.mapOnly == false && input.hasView && decision.action == .land
      && decision.helpReason == nil
    {
      evidence = "registered picture"
    } else if emergency != nil {
      evidence = input.hasView ? "view supplied" : "no LandingView"
    } else if decision.helpReason == .landingSiteUnverified {
      evidence = "unverified"
    } else if let shaftAge, (0...0.5).contains(shaftAge), decision.action != .none,
      decision.helpReason != .confirmationRequested, input.pose.source == .camera
    {
      evidence = "proved shaft"
    } else {
      evidence = "unknown"
    }
  }
}

/// Keep the selected inequality in its original units. A guard rejection
/// before any map call is observable as a count, never as zero metres free.
struct Veto: Encodable {
  let positionWarning = PositionNotice.warning
  let i: Int
  let cause, measure, unit: String
  let value: Double
  let limit: Double?
  let sweep: Sweep?
  var hover: HoverClosure?

  static func direction(_ rate: P, _ wish: FlightWish) -> (String, Double, Double?) {
    let speed = rate.norm
    if abs(wish.turn) > 0.1 && wish.phase != .hover {
      return ("turn speed", speed, 0.03)
    }
    guard wish.velocity.norm > 0 else { return ("speed", speed, nil) }
    let dot = (rate * (wish.velocity / wish.velocity.norm)).sum()
    return ("along wish", dot, speed * cos(0.1))
  }

  init(
    _ tick: Int, _ input: GuardInputs, _ wish: FlightWish, _ refusal: Refusal?,
    history: HoverHistory? = nil
  ) throws {
    func measured<T>(_ number: T?) throws -> T {
      guard let number else { throw DroneFailure.refused("Missing veto measurement") }
      return number
    }
    i = tick
    cause = refusal?.conditions.first ?? "unclassified"
    sweep = refusal?.limitingProbe
    if let sweep {
      if cause == HoverClosure.label, let p = input.pose.body?.position,
        let map = input.map as? Volume
      {
        hover = HoverClosure(p, sweep, map: map, history: history)
      }
      (measure, value, limit, unit) = ("proved travel", sweep.proved, sweep.limit, "m")
      return
    }
    switch cause {
    case "height mismatch":
      (measure, value, limit, unit) = (
        "height residual", try measured(refusal?.altitudeError),
        0.1 + min(0.1, 2 * input.pose.error), "m"
      )
    case "heading mismatch":
      (measure, value, limit, unit) = ("yaw residual", try measured(refusal?.yawError), 0.15, "rad")
    case "pad mismatch":
      (measure, value, limit, unit) = (
        "pad distance", try measured(refusal?.padDistance), 0.05, "m"
      )
    case "speed limit":
      (measure, value, limit, unit) = (
        "speed cap", try measured(refusal?.queriedSpeedLimit), 0, "m/s"
      )
    case "visual direction", "FC direction":
      let rate = try measured(cause == "FC direction" ? refusal?.controller : refusal?.visual)
      (measure, value, limit) = Self.direction(rate, wish)
      unit = "m/s"
    case "brake outside envelope":
      (measure, value, limit, unit) = (
        "required stop before map", try measured(refusal?.rejectedStop), nil, "m"
      )
    case "missing ceiling":
      (measure, value, limit, unit) = ("finite ceiling", 0, 1, "count")
    case "outside envelope":
      (measure, value, limit, unit) = ("request probes reaching map", 0, 1, "count")
    default:
      (measure, value, limit, unit) = (
        "map queries, guard condition unavailable", Double(refusal?.sweeps.count ?? 0), nil, "count"
      )
    }
  }
}

/// Opt-in observer of the 81e0b7f2a guard. Missing fields on other revisions
/// stay absent. Read the live post-decision state, never advance a second guard.
final class DescentCharge: Encodable, Sendable {
  static let enabled = ProcessInfo.processInfo.environment["SORTIE_CHARGE"] == "1"
  typealias V = SIMD3<Double>
  typealias Place = (time: Double, position: V, error: Double,
                     own: [(steered: V, asked: V)], reach: Double)
  let hullHalfExtents: V
  let hullRadius, wideRadius: Double
  let leapGap: V?
  let blind, placeLimit, unseen, placeError, placeTime: Double?
  let placePosition, drift, seenOut: V?
  let seenPaid, acceptedLaunchGap, launchTolerance, tightSince: Double?
  let roomEmergency: Bool?
  let finalCheck, withoutUnseen: Sweep?

  @inline(never)
  init?(_ input: GuardInputs, after: FlightGuardCore) {
    guard Self.enabled else { return nil }
    let core = Mirror(reflecting: after)
    let e = input.profile.halfExtents
    hullHalfExtents = e
    hullRadius = hypot(e.x, e.z)
    wideRadius = (e * e).sum().squareRoot() + 0.08
    leapGap = core.descendant("witness", "leap", "some", "gap") as? V
    if let plus = core.descendant("blind", "plus") as? V,
      let minus = core.descendant("blind", "minus") as? V
    {
      // Later guards retain non-refundable charges and account for a
      // pending leap. Neither field exists on the original 81e0b7f2a.
      let keptPlus = core.descendant("blind", "kept", "plus") as? V ?? .zero
      let keptMinus = core.descendant("blind", "kept", "minus") as? V ?? .zero
      let gap = leapGap ?? .zero
      let extent = pointwiseMax(plus + keptPlus + pointwiseMax(-gap, .zero),
                                minus + keptMinus + pointwiseMax(gap, .zero))
      blind = (extent * extent).sum().squareRoot()
    } else { blind = nil }
    placeLimit = core.descendant("placeLimit") as? Double
    if let blind, let placeLimit { unseen = max(blind, placeLimit) } else { unseen = nil }
    seenPaid = core.descendant("seenDrift", "paid") as? Double
    seenOut = core.descendant("seenDrift", "out") as? V
    roomEmergency = core.descendant("roomEmergency") as? Bool
    tightSince = core.descendant("tight", "some", "time") as? Double
    let history = core.descendant("wander", "places") as? [Place]
    placeError = history?.last?.error
    placeTime = history?.last?.time
    placePosition = history?.last?.position
    drift = history.map(Self.provedDrift)
    if roomEmergency == true, let last = history?.last, let drift, let unseen {
      finalCheck = Self.sweep(input, core: core, place: last, drift: drift, margin: unseen)
      withoutUnseen = Self.sweep(input, core: core, place: last, drift: drift, margin: 0)
    } else { finalCheck = nil; withoutUnseen = nil }
    if Mirror(reflecting: input.prior).descendant("witness", "reference", "some") == nil,
      let first = core.descendant("witness", "reference", "some") as? PoseEstimate,
      let p = first.body?.position, let pad = core.descendant("launch", "some") as? V
    {
      acceptedLaunchGap = hypot(p.x - pad.x, p.z - pad.z)
      launchTolerance = 0.1 + min(0.15, 3 * first.error)
    } else { acceptedLaunchGap = nil; launchTolerance = nil }
  }

  // Shadow only the computed ProvedDrift.drift getter at 81e0b7f2a.
  // The controller's seenOut above is a distance, not this velocity.
  private static func provedDrift(_ places: [Place]) -> V {
    guard let last = places.last else { return .zero }
    var out = V.zero
    for i in [0, 2] {
      var lo = -Double.infinity, hi = Double.infinity, sure = 0.0
      for old in places.dropLast().reversed() {
        let dt = last.time - old.time
        var least = Double.infinity, most = -Double.infinity, leant = 0.0
        let reach = Int((max(last.reach, old.reach) / 0.05).rounded(.up))
        for (new, was) in zip(last.own, old.own).prefix(reach + 1) {
          let own = new.steered[i] - was.steered[i], step = new.asked[i] - was.asked[i]
          least = min(least, own + min(0, step))
          most = max(most, own + max(0, step))
          leant = max(leant, abs(own))
        }
        let net = last.position[i] - old.position[i], error = last.error + old.error + 0.09 * leant
        let a = (net - most - error) / dt, b = (net - least + error) / dt
        if a > hi || b < lo { break }
        lo = max(lo, a)
        hi = min(hi, b)
        if max(lo, -hi) > sure { (sure, out[i]) = (max(lo, -hi), lo > 0 ? hi : lo) }
      }
    }
    return out
  }

  /// Replay just the final 0.1 s descent check on the same immutable maps.
  /// Report the first failing level and compare with the blind margin removed.
  struct Sweep: Encodable {
    let depth, bottom, reach, halfWidth, mapTravel: Double
    let allowed: Bool
  }
  private static func sweep(_ input: GuardInputs, core: Mirror, place: Place, drift: V,
                            margin: Double) -> Sweep? {
    let pace = (drift * drift).sum().squareRoot()
    guard pace > 0, let h = input.telemetry.height,
      let pressure = core.descendant("readings", "pressure") as? Double,
      let step = core.descendant("readings", "halfStep") as? Double,
      let current = core.descendant("boundary") else { return nil }
    let heightError = step + pressure
    var maps = [input.map], areas = [Mirror(reflecting: current)]
    if let proof = core.descendant("holdProof", "some") {
      let old = Mirror(reflecting: proof)
      guard let map = old.descendant("map") as? any FreeSpace,
        let boundary = old.descendant("boundary") else { return nil }
      maps.append(map)
      areas.append(Mirror(reflecting: boundary))
    }
    let p = place.position, along = drift / pace, e = input.profile.halfExtents
    let aside = V(margin, 0, margin)
    let wide = V(repeating: (e * e).sum().squareRoot() + 0.08 + place.error) + aside
    let body = V(hypot(e.x, e.z), e.y, hypot(e.x, e.z)) + V(repeating: place.error) + aside
    let after = input.now - place.time + 0.1 + 1.5
    func reach(_ drop: Double) -> Double { pace * (after + drop / 0.25) }
    func depth(_ distance: Double) -> Double {
      [0.0, 0.5, 1.0].reduce(0.0) { maximum, part in
        let q = p + along * (distance * part)
        let floors = maps.compactMap { $0.ground(at: [q.x, q.z]) }
        let drop = floors.map { p.y - $0.height + $0.error }.max() ?? (max(0, h) + heightError)
        return max(maximum, drop)
      }
    }
    let deep = depth(reach(depth(reach(max(0, h) + heightError))))
    func check(_ q: V, _ box: V, _ distance: Double, _ bottom: Double) -> Sweep {
      let end = q + along * distance
      let allowed = areas.allSatisfy { area in
        guard let tie = area.descendant("tieError") as? Double,
          let active = area.descendant("active", "some") as? Mission,
          let ceiling = area.descendant("controls", "some", "ceiling") as? Double,
          let mission = area.descendant("mission", "some") as? Mission else { return false }
        let size = box + V(repeating: tie)
        let parcel = area.descendant("parcel", "some") as? Mission
        return q.y + size.y < min(ceiling, mission.heightLimit)
          && active.allows(from: q, to: end, halfExtents: size)
          && (parcel?.allows(from: q, to: end, halfExtents: size) ?? true)
      }
      let travel = maps.map {
        $0.freeTravel(from: q, along: along, halfExtents: box, limit: distance)
      }.min()!
      return Sweep(depth: deep, bottom: bottom, reach: distance, halfWidth: box.x,
                   mapTravel: travel, allowed: allowed)
    }
    func clear(_ s: Sweep) -> Bool { s.allowed && s.mapTravel == s.reach }
    let initial = check(p, clear(check(p, wide, 0.001, 0)) ? wide : body, reach(deep), 0)
    if !clear(initial) { return initial }
    let low = deep - 0.2
    var top = 0.0
    while top < low - body.y {
      let bottom = min(top + 0.25, low - body.y), slab = V(0, (bottom - top) / 2, 0)
      let q = p - V(0, (top + bottom) / 2, 0)
      if let box = [wide, body].first(where: {
        bottom + $0.y <= low + 1e-9 && clear(check(q, $0 + slab, 0.001, bottom))
      }) {
        let s = check(q, box + slab, reach(bottom), bottom)
        if !clear(s) { return s }
      }
      top = bottom
    }
    return initial
  }
}
