import DroneKit
import Foundation

/// A whole-room first pass. Pair each wall across a lateral baseline,
/// alternate the order of upper and lower frusta, then turn to the next
/// wall at the shared corner. Only the live checks below can offer a leg.
struct RoomPass {
  typealias Cause = RoomInterruptions.Cause
  var episodes = RoomInterruptions()
  private(set) var reason = "settle launch"
  private(set) var serial = 0
  private(set) var aim: RoomView?
  private(set) var tick = -Double.infinity
  private var targetPitch: Double?
  private var pending: [RoomView]
  private var completed = [RoomView]()
  /// Every picture so far, over all passes.
  private(set) var taken = 0
  private var pass = 1
  /// Another room waits: leave once every wall has been seen, without the finer passes.
  var goesOn = false
  private let finishing: Bool
  private var pictures: RoomFinish?
  private var close: RoomFinish?
  private var surface = RoomSurfaceWork()
  private var failedSearch: Double?
  private var issuedAt = 0.0
  private var proof: Point?
  private var activeRoute = RoomCorridor(kind: "active")
  private var lastGood: RoomView?
  private var behind: RoomView?
  private var shutter = RoomShutter()
  private var start: Double?
  private var deadline = 0.0
  private var progress = 0.0
  private var best = Double.infinity
  private var blocked: Double?
  private var retry = 0.0
  private var revisit = 0.0
  private var look = 0
  private var selection = 0
  private var attemptsAtCell = RoomAttempts()
  private var looking: Key?
  private var baseline: RoomBaseline?
  private var latest: DepthView?
  private var testedLaunch = false
  private var queuedGap: Key?
  private var gapSince: Double?
  private var captureStarted = false
  private var wallSweep = false
  private var sweepWalls: Bool?

  // A backed-off launch station means we lost the planned baseline.
  // Preserve the verified heading and use just the vertical sweep then.
  static func canSweep(first: RoomView, admitted: Point) -> Bool {
    (first.position - admitted).length <= 0.09
  }
  private var nextBaseline = 0.0
  private let probeSpeed: Double
  private let probeEnabled, joint, surfaceDetail: Bool
  private var selectedLook: RoomView?
  private var sparse = RoomLook.Shortage()
  private(set) var hint: String?
  var clock = RoomClock()
  private var attempts = [Int: Int]()

  static func walls(home: Point) -> [RoomView] {
    var views = [RoomView]()
    for side in 0..<4 {
      let yaw = -Double(side) * .pi / 2
      let right = Point(cos(yaw), 0, sin(yaw))
      let front = Point(sin(yaw), 0, -cos(yaw))
      for sign in [-1.0, 1.0] {
        let station = home + (right * sign - front) * 0.8
        for tilt in [sign * 0.4, -sign * 0.4] {
          views.append(
            RoomView(node: views.count, position: station, yaw: wrapped(yaw), pitch: tilt))
        }
      }
    }
    return views
  }

  init(home: Point, surfaceDetail: Bool = false, finishing: Bool = false) {
    self.finishing = finishing
    self.surfaceDetail = surfaceDetail
    let env = ProcessInfo.processInfo.environment
    let speed = RoomLook.probe(env["DRONE_HOLD_CM"])
    probeEnabled = speed != nil
    probeSpeed = speed ?? 0
    joint = env["DRONE_ROOM_BASELINE"] != "1"
    pending = Self.walls(home: home)
  }

  mutating func observe(_ depth: DepthView) {
    latest = depth
    if let attempt = baseline, !attempt.measured, let point = attempt.landmark,
      depth.time > attempt.began, RoomBaseline.range(at: point, in: depth) == true
    {
      baseline?.measured = true
      print("ROOM_RANGE", depth.time, depth.time - attempt.began)
    }
  }

  private mutating func endBaseline(now: Double, result: String) {
    guard let baseline else { return }
    print("ROOM_BASE", now, result, baseline.speed, baseline.key.x, baseline.key.y, baseline.key.z)
    self.baseline = nil
    nextBaseline = now + 3
  }

  mutating func interrupt(_ cause: Cause, now: Double) {
    if cause != .unavailable { sparse = RoomLook.Shortage() }
    endBaseline(now: now, result: cause.rawValue)
    episodes.record(cause, at: now)
    shutter = RoomShutter()
    reason = cause.rawValue
  }

  mutating func skip(_ why: String, now: Double) {
    guard let aim else { return }
    print("ROOM_SKIP", now, why, aim.node)
    let proposed = pending.remove(at: selection)
    attempts[proposed.node, default: 0] += 1
    if finishing {
      if close != nil {
        close?.failed(aim)
      } else {
        let again = surface.retry(proposed)
        if again { pending.append(proposed) }
        print("ROOM_RETRY", now, pass, proposed.node, again, pending.count)
      }
    } else {
      pending.append(proposed)
    }
    self.aim = nil
    proof = nil
    shutter = RoomShutter()
    reason = why
    blocked = nil
  }

  private mutating func pitchCommand(_ pitch: Double) -> Double {
    if targetPitch != pitch {
      serial += 1
      targetPitch = pitch
    }
    return pitch
  }

  /// No movement during a home-proof gap. Use the camera to observe the
  /// first missing cell, alternating with the strongest local bearings.
  private mutating func inspect(
    _ cause: Cause, missing: Point?, current: Point,
    yaw: Double, pitch: Double, field: LandmarkField, lens: Lens, range: ClosedRange<Double>,
    now: Double, rate: Double, canHold: Bool, alternatives: [Key] = [], camera: Point? = nil
  ) -> FlightWish {
    if episodes.active != cause {
      revisit = 0
      look = 0
    }
    interrupt(cause, now: now)
    guard canHold else { return .init(phase: .hover) }
    // A proof gap still forbids departure. Stop the inspection cycle
    // once two cell looks and their recovery bearings are spent.
    if finishing && cause.group == "C" && look >= 4 && now >= revisit {
      reason = "Waiting for proved return"
      return .init(phase: .hover)
    }
    if now >= revisit {
      revisit = now + 2.5
      look += 1
      looking = nil
      selectedLook = nil
      if joint, look % 2 == 1 {
        let origin = camera ?? current
        for k in alternatives.prefix(8) where attemptsAtCell.available(k, from: current) {
          let ray = k.centre - origin
          guard
            let view = RoomLook.choose(
              ray: ray, from: origin, yaw: yaw, pitch: pitch, range: range, field: field, lens: lens
            ),
            attemptsAtCell.claim(k, from: current)
          else { continue }
          selectedLook = view
          looking = k
          print("ROOM_PROBE", now, k.x, k.y, k.z, current.x, current.y, current.z)
          print("ROOM_JOINT", now, k.x, k.y, k.z, view.yaw, view.pitch)
          break
        }
      } else if !joint, let missing, look % 2 == 1 {
        let k = Key(missing)
        if attemptsAtCell.claim(k, from: current) {
          looking = k
          print("ROOM_PROBE", now, k.x, k.y, k.z, current.x, current.y, current.z)
        } else {
          print("ROOM_EXHAUSTED", now, k.x, k.y, k.z)
        }
      }
    }
    var direction = lastGood?.yaw ?? yaw
    var elevation = lastGood?.pitch ?? 0
    if joint, let selectedLook, let k = looking {
      let origin = camera ?? current
      let view = RoomView(
        node: -1, position: origin, yaw: selectedLook.yaw, pitch: selectedLook.pitch)
      guard
        RoomLook.enough(
          RoomLook.separate(ray: k.centre - origin, view: view, field: field, lens: lens)),
        RoomFlight.supports(view, from: origin, yaw: yaw, pitch: pitch, field: field, lens: lens),
        RoomFlight.supports(view, from: current, yaw: yaw, pitch: pitch, field: field, lens: lens)
      else { return .init(phase: .hover) }
      let delta = wrapped(view.yaw - yaw)
      let limit = min(0.25, rate)
      return .init(
        phase: abs(delta) > 0.04 ? .turn : .hover, turn: max(-limit, min(limit, delta)),
        gimbalPitch: pitchCommand(view.pitch))
    }
    if let missing = looking?.centre, (missing - current).length > 0.05 {
      let ray = missing - current
      direction = atan2(ray.x, -ray.z)
      elevation = asin(ray.y / ray.length)
    } else if cause.group == "C" && !pending.isEmpty {
      // Stationary work on other frusta while the route is closed.
      let other = pending[(look / 2) % pending.count]
      direction = other.yaw
      elevation = other.pitch
    }
    var desired = 0.0
    var turn = 0.0
    var bestScore = -Double.infinity
    let angles = [direction, yaw, lastGood?.yaw ?? yaw]
    let here = field.visible(from: current, yaw: yaw, pitch: pitch, lens: lens)
    for angle in angles {
      if !here.established && angle != yaw { continue }
      for level in [elevation, 0, -0.25, 0.25, -0.5, 0.5] where range.contains(level) {
        let support = field.visible(from: current, yaw: angle, pitch: level, lens: lens)
        guard support.established else { continue }
        let score = support.score - abs(wrapped(angle - direction)) - abs(level - elevation)
        if score <= bestScore { continue }
        let view = RoomView(node: -1, position: current, yaw: angle, pitch: level)
        guard
          angle == yaw
            || RoomFlight.supports(
              view, from: current, yaw: yaw, pitch: pitch, field: field, lens: lens)
        else { continue }
        desired = level
        turn = wrapped(angle - yaw)
        bestScore = score
      }
    }
    guard bestScore.isFinite else { return .init(phase: .hover) }
    let cap = min(0.25, rate)
    return .init(
      phase: abs(turn) > 0.04 ? .turn : .hover, turn: max(-cap, min(cap, turn)),
      gimbalPitch: pitchCommand(desired))
  }

  mutating func request(
    planner: RoomTour, sketch: RoomSketch, survey: Survey, pose: PoseEstimate,
    telemetry: Telemetry, body: Pose, now: Double, remaining: Double, interval: Double,
    minimum: Point
  ) -> FlightWish? {
    tick = now
    let p = body.position
    let yaw = body.yaw
    let home = planner.home
    let profile = planner.profile
    let map = survey.volume
    let lens = profile.lens
    let field = survey.landmarks
    let hold = FlightWish(phase: .hover)
    let back = FlightBudget.travel(from: p, path: [home]) + FlightBudget.touchdown
    guard remaining > back + 50 else {
      interrupt(.reserve, now: now)
      return nil
    }
    let age = now - min(telemetry.receivedAt, pose.time)
    let bound = pose.positionBound(age: age)
    let rate = min(0.68, VisualGuidance.rate(lens: lens, interval: interval, lateral: 0, depth: 1))
    let sweep = BrakeSweep(
      pose: pose, telemetry: telemetry, profile: profile, launch: map.launch, now: now)
    let weak: Cause? =
      pose.confidence < 0.75
      ? .confidence
      : !pose.forApproach(at: now) || rate <= 0
        ? .limits
        : pose.camera?.sane != true
          || telemetry.gimbalPitch.map(profile.gimbalRange.contains) != true
          ? .camera : sweep == nil ? .fix : nil
    guard weak == nil, let sweep, let pitch = telemetry.gimbalPitch else {
      interrupt(weak ?? .fix, now: now)
      if episodes.record(weak ?? .fix, at: now) == .returning && map.clear(p, home, minimum) {
        reason = "retrace lacks approach"
        return nil
      }
      return hold
    }
    var box = sweep.stationBox(speed: 0.05)
    for i in 0..<3 { box[i] = max(box[i], minimum[i]) }
    let admission = box
    if let proof {
      let r = hypot(profile.halfExtents.x, profile.halfExtents.z)
      let extra = pose.sweepBound(
        age: age, speed: 0.05, braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
      let baseline = Point(r, profile.halfExtents.y, r) + 0.08 + extra
      for i in 0..<3 { box[i] = max(proof[i], minimum[i], baseline[i]) }
    }
    guard box.sane else {
      interrupt(.limits, now: now)
      if episodes.record(.limits, at: now) == .returning && map.clear(p, home, minimum) {
        reason = "retrace lacks limits"
        return nil
      }
      return hold
    }
    activeRoute.sample(map: map, p: p, home: home, box: box, now: now)
    let currentFits = map.fits(p, box)
    if !currentFits || !map.clear(p, home, box) {
      let cause: Cause = !currentFits ? .current : map.fits(home, box) ? .route : .pad
      let gaps = activeRoute.blockers.filter { attemptsAtCell.available($0, from: p) }
      let fwd = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
      func rank(_ k: Key) -> Double {
        let d = k.centre - p
        return (d * fwd).sum() / max(0.01, d.length)
      }
      let options =
        joint && currentFits && (now >= revisit || episodes.active != cause)
        ? gaps.filter {
          RoomLook.likely($0, from: pose.camera?.position ?? p, room: planner, map: map)
        }
        .sorted { rank($0) > rank($1) } : []
      let key = gaps.max { rank($0) < rank($1) }
      let missing = key?.centre
      if let key { queuedGap = key }
      gapSince = gapSince ?? now
      if aim != nil && (now - (gapSince ?? now) >= 0.6 || map.clear(p, home, admission)) {
        skip("lost return", now: now)
      }
      if episodes.active != cause { print("ROOM_GAP", now, cause.rawValue, box, missing as Any) }
      return inspect(
        cause, missing: missing, current: p, yaw: yaw, pitch: pitch, field: field, lens: lens,
        range: profile.gimbalRange, now: now, rate: rate, canHold: currentFits,
        alternatives: options, camera: pose.camera?.position)
    }
    gapSince = nil
    let here = field.visible(from: p, yaw: yaw, pitch: pitch, lens: lens)
    if !here.established {
      endBaseline(now: now, result: "landmarks")
      let action = episodes.record(.landmarks, at: now)
      if action == .returning {
        if joint { hint = RoomLook.hint(yaw: yaw) }
        reason = hint ?? "retrace failed"
        return nil
      }
      // No translation or yaw on a blind bearing, even for a retrace.
      return inspect(
        .landmarks, missing: nil, current: p, yaw: yaw, pitch: pitch, field: field, lens: lens,
        range: profile.gimbalRange, now: now, rate: rate, canHold: true)
    }
    // Rehearse a level transit as well as the requested photograph.
    // With stereo live, tipping down in transit can draw a floor band
    // across the launch columns before reaching a second station.
    let levelTransit = joint && !surfaceDetail && completed.isEmpty && pass == 1
    if let cause = episodes.active, cause.group == "B",
      episodes.record(cause, at: now) == .retrace, let prior = behind
    {
      // Backtrack only after a complete fix and a fresh admission.
      let delta = prior.position - p
      let station = RoomView(node: -1, position: prior.position, yaw: yaw, pitch: pitch)
      if delta.length > 0.09, (prior.position - home).length < (p - home).length,
        rejected(station) == nil
      {
        let speed = sweep.speed(along: delta / delta.length, request: 0.15, in: map)
        if speed > 0 {
          reason = "retrace"
          return .init(
            phase: .explore, velocity: delta * (speed / delta.length),
            gimbalPitch: pitchCommand(pitch))
        }
      }
    }
    if episodes.active != nil && episodes.active != .unavailable {
      episodes.record(nil, at: now)
      if aim != nil {
        progress = now + 2
        deadline = now + 12
      }
    }
    if let lastGood, (lastGood.position - p).length > 0.25 {
      behind = lastGood
      self.lastGood = nil
    }
    if lastGood == nil { lastGood = RoomView(node: -1, position: p, yaw: yaw, pitch: pitch) }
    if start == nil { start = now }
    if now - (start ?? now) < 0.5 {
      reason = "settle launch"
      return hold
    }
    func rejected(_ v: RoomView, footprint: Point? = nil) -> String? {
      let checkBox = footprint ?? box
      let q = v.position
      let delta = q - p
      let time = abs(wrapped(v.yaw - yaw)) / rate + abs(v.pitch - pitch) / 0.16 + 3
      guard profile.gimbalRange.contains(v.pitch),
        FlightBudget.canSurvey(
          remaining: remaining - time, returnSeconds: back,
          detour: FlightBudget.travel(from: p, path: [q]))
      else { return "budget" }
      guard RoomFlight.reversible(p, q, home: home, map: map, box: checkBox) else { return "proof" }
      if delta.length > 0.09 {
        guard map.stationError(at: q, currentBound: bound) <= 2 * Key.size,
          map.canSeePassage(from: q, through: p, home: home),
          map.canSeePassage(from: q, through: (p + q) / 2, home: home)
        else { return "precision" }
        guard sweep.speed(along: delta / delta.length, request: 0.05, in: map) > 0 else {
          return "brake"
        }
      }
      guard RoomFlight.supports(v, from: p, yaw: yaw, pitch: pitch, field: field, lens: lens),
        RoomFlight.supports(v, from: home, yaw: v.yaw, pitch: v.pitch, field: field, lens: lens),
        RoomFlight.supports(v, from: p, yaw: v.yaw, pitch: v.pitch, field: field, lens: lens),
        RoomFlight.supports(
          RoomView(node: -1, position: p, yaw: v.yaw, pitch: v.pitch), from: p, yaw: yaw,
          pitch: pitch, field: field, lens: lens)
      else { return "landmarks" }
      if levelTransit && delta.length > 0.09 {
        let level = RoomView(node: -1, position: q, yaw: v.yaw, pitch: 0)
        guard profile.gimbalRange.contains(0),
          RoomFlight.supports(level, from: p, yaw: yaw, pitch: pitch, field: field, lens: lens),
          RoomFlight.supports(v, from: q, yaw: v.yaw, pitch: 0, field: field, lens: lens)
        else { return "landmarks" }
      }
      return nil
    }
    // Prove a complete triangle on every sample, even when coming back.
    // A local proof gap on the next leg is eligible. A gap *home* is not.
    func admitted(_ attempt: RoomBaseline) -> Bool {
      var station = sweep.stationBox(speed: max(0.05, attempt.speed))
      for i in 0..<3 { station[i] = max(station[i], box[i]) }
      guard station.sane,
        RoomBaseline.permits(
          attempt.cause, approach: pose.forApproach(at: now),
          supported: here.established, canReturn: map.clear(p, home, station)),
        RoomFlight.reversible(attempt.origin, attempt.tip, home: home, map: map, box: station),
        FlightBudget.canSurvey(
          remaining: remaining - 8, returnSeconds: back,
          detour: FlightBudget.travel(from: p, path: [attempt.tip, attempt.origin]))
      else { return false }
      for q in [attempt.origin, attempt.tip] {
        let view = RoomView(node: -1, position: q, yaw: yaw, pitch: pitch)
        guard rejected(view, footprint: station) == nil,
          map.stationError(at: q, currentBound: bound) <= 2 * Key.size,
          map.canSeePassage(from: q, through: p, home: home),
          map.canSeePassage(from: q, through: (p + q) / 2, home: home)
        else { return false }
      }
      return true
    }
    if probeEnabled, !testedLaunch, let latest, (0...0.5).contains(now - latest.time) {
      testedLaunch = true
      print("ROOM_RANGE_CHECK", now, probeSpeed, box.x, box.y)
      // Use one missing launch range on an actual tracked bearing. Hold
      // heading fixed and try to regain the same pixel's depth after
      // reprojecting the point, without any translation on a weak fix.
      let fwd = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
      var target: Point?
      var bestCos = 0.8
      _ = field.visible(
        from: p, yaw: yaw, pitch: pitch, lens: lens,
        include: { point in
          let d = point - p
          let cosine = (d * fwd).sum() / max(0.01, d.length)
          if cosine > bestCos && RoomBaseline.range(at: point, in: latest) == false {
            target = point
            bestCos = cosine
          }
          return true
        })
      if let target {
        let key = Key(target)
        for q in RoomBaseline.options(from: p, lookingAt: key, home: home) {
          var attempt = RoomBaseline(
            origin: p, tip: q, key: key, now: now, speed: probeSpeed, cause: .landmarks)
          attempt.landmark = target
          guard admitted(attempt), attemptsAtCell.claim(key, from: p) else {
            let full = sweep.stationBox(speed: max(0.05, probeSpeed))
            print(
              "ROOM_RANGE_VETO", now, key.x, key.y, key.z, full.x, full.y, map.fits(p, full),
              map.fits(q, full), map.clear(p, home, full))
            continue
          }
          print("ROOM_BASE", now, "start", probeSpeed, key.x, key.y, key.z, p, q, "landmark")
          baseline = attempt
          break
        }
      }
    }
    if var attempt = baseline {
      let resolved =
        attempt.landmark != nil ? attempt.measured : map.open(attempt.key, lifting: false)
      if let q = attempt.next(from: p, now: now, resolved: resolved), admitted(attempt) {
        baseline = attempt
        reason = "baseline"
        let delta = q - p
        guard attempt.speed > 0, delta.length > 0.01 else { return hold }
        let direction = delta / delta.length
        let speed = sweep.speed(
          along: direction, request: min(attempt.speed, delta.length * 2), in: map)
        guard speed > 0 else { return hold }
        return .init(phase: .explore, velocity: direction * speed)
      }
      endBaseline(now: now, result: attempt.measured ? "range" : resolved ? "free" : "unproved")
      retry = 0
    }
    if finishing && pictures == nil {
      pictures = surface.sheet(planner, sketch: sketch, map: map, completed: completed)
    }
    if let v = aim {
      if (finishing && now - issuedAt > 30) || now > deadline || now > progress {
        skip(reason, now: now)
      } else if let why = rejected(v) {
        blocked = blocked ?? now
        if now - (blocked ?? now) < 0.6 {
          reason = why
          return hold
        }
        skip(why, now: now)
      } else {
        blocked = nil
      }
    }
    if aim == nil {
      // Skipping an old aim cancels its admission. A replacement must
      // use today's full stopping box, including actual momentum.
      box = admission
      guard map.fits(p, box), map.clear(p, home, box) else {
        interrupt(!map.fits(p, box) ? .current : map.fits(home, box) ? .route : .pad, now: now)
        return hold
      }
      if pending.isEmpty {
        func place(_ q: Point) -> Bool {
          RoomFlight.reversible(p, q, home: home, map: map, box: box)
            && ((q - p).length <= 0.09
              || map.stationError(at: q, currentBound: bound) <= 2 * Key.size)
        }
        if close == nil {
          print("ROOM_END", now, pass, completed.count)
          if goesOn {
            reason = "next room"
            return nil
          }
          if finishing {
            let witnesses = pictures?.witnesses ?? 0
            if surface.advance(witnesses: witnesses) {
              pending = surface.next(
                planner, sketch: sketch, map: map, completed: completed, station: place)
            }
            print(
              "ROOM_SURFACE", now, pass, pictures?.paired.count ?? 0, pictures?.waiting ?? 0,
              surface.retired.count, pending.count)
            if !pending.isEmpty {
              pictures = surface.sheet(planner, sketch: sketch, map: map, completed: completed)
            }
          } else if let detail = planner.plan(
            sketch, map: map, detailAfter: completed, surfaceDetail: surfaceDetail, station: place),
            !detail.views.isEmpty
          {
            pending = detail.views
          } else {
            reason = "complete"
            return nil
          }
          if finishing && pending.isEmpty {
            let bank = planner.finish(
              sketch, map: map, after: completed,
              station: { q in
                RoomFlight.reversible(home, q, home: home, map: map, box: box)
              })
            print("ROOM_CLOSE", now, bank.targets.count, bank.paired.count, bank.options.count)
            close = bank
          }
          attempts = [:]
          pass += 1
        }
        if var bank = close {
          let here = RoomView(node: -1, position: p, yaw: yaw, pitch: pitch)
          let choice = bank.pick(from: here, station: place, reject: { rejected($0) })
          close = bank
          guard let choice else {
            if bank.life.exhausted {
              reason = "No new detail in four attempts"
            } else if bank.refusals["budget"] != nil {
              reason = "Saving power to return"
            } else if bank.refusals["landmarks"] != nil {
              reason = "Too few landmarks for more detail"
            } else if bank.refusals.isEmpty {
              reason = "No new close pairs available"
            } else {
              reason = "No more proved close views"
            }
            hint = reason
            print("ROOM_FINISHED", now, reason, bank.paired.count, bank.refusals)
            print("ROOM_END", now, pass, completed.count)
            return nil
          }
          pending = [choice]
        }
      }
      if now >= retry {
        // Keep adjacent aims on one heading. For a poor wall, widen
        // the bearing or back up before trying the next heading.
        var rejects = [String: Int]()
        var unsupported: Double?
        let ordered = pending.indices.sorted { i, j in
          func cost(_ k: Int) -> Double {
            let v = pending[k]
            return Double(attempts[v.node, default: 0]) * 6 + abs(wrapped(v.yaw - yaw)) * 2
              + Double(k) * 0.35
          }
          return cost(i) < cost(j)
        }
        // At most one attempt before trying the rest of the queue.
        // The still control uses the same target, box checks and deadline.
        if probeEnabled && now >= nextBaseline
          && (queuedGap != nil || episodes.active == .unavailable
            || (completed.isEmpty && map.captureBound >= 0.08))
        {
          nextBaseline = now + 2
          for index in ordered {
            let v = pending[index]
            let recent = queuedGap.flatMap { k -> Key? in
              let ray = k.centre - p
              let fwd = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
              return !map.open(k, lifting: false) && (ray * fwd).sum() > ray.length * 0.85 ? k : nil
            }
            queuedGap = nil
            guard
              let key = recent
                ?? RoomBaseline.target(
                  from: p, to: v.position, yaw: yaw, pitch: pitch,
                  box: box, map: map, attempts: attemptsAtCell)
            else { continue }
            for q in RoomBaseline.options(from: p, lookingAt: key, home: home) {
              let attempt = RoomBaseline(origin: p, tip: q, key: key, now: now, speed: probeSpeed)
              guard admitted(attempt), attemptsAtCell.claim(key, from: p) else { continue }
              print("ROOM_BASE", now, "start", probeSpeed, key.x, key.y, key.z, p, q)
              baseline = attempt
              reason = "baseline"
              return hold
            }
          }
        }
        search: for i in ordered {
          let v = pending[i]
          let front = Point(sin(v.yaw), 0, -cos(v.yaw))
          let right = Point(cos(v.yaw), 0, sin(v.yaw))
          var places = [v.position]
          if pass == 1 {
            let lateral: Double = (v.node % 4 < 2) ? -0.72 : 0.72
            places.append(v.position - front * 0.3)
            places.append(home + (v.position - home) * 0.75)
            places.append(home + right * lateral)
            places.append(home + (v.position - home) * 0.5)
            // Reuse a proved baseline when the nominal corner is behind
            // furniture. Re-admit every alternative from this picture.
            var alternatives = [home, p] + completed.map(\.position)
            let offset = right * lateral
            alternatives.append(home + offset - front * 0.55)
            alternatives.append(home + offset + front * 0.4)
            alternatives.append(home + offset * 0.6)
            alternatives.append(home - front * 0.6)
            alternatives.append(home + front * 0.6)
            for alt in alternatives where !places.contains(where: { ($0 - alt).length < 0.12 }) {
              places.append(alt)
            }
            if let last = completed.last, last.node / 2 == v.node / 2 { places.insert(p, at: 0) }
          }
          if joint && close == nil {
            if pass > 1 { places.append(v.position - front * 0.30) }
            if levelTransit {
              // Raise by a single cell only if the full tests pass.
              let lifted = places.prefix(5).map { $0 + Point(0, Key.size, 0) }
              places = lifted + places
            }
            // With home proved again, prefer a regular tour station that
            // also sees an unresolved gap. Keep every admission below.
            if let key = queuedGap, !map.open(key, lifting: false) {
              if let index = places.firstIndex(where: { q in
                guard attemptsAtCell.available(key, from: q),
                  RoomLook.likely(key, from: q, room: planner, map: map)
                else { return false }
                let view = RoomView(node: v.node, position: q, yaw: v.yaw, pitch: v.pitch)
                return RoomLook.enough(
                  RoomLook.separate(ray: key.centre - q, view: view, field: field, lens: lens))
              }) {
                let preferred = places.remove(at: index)
                places.insert(preferred, at: 0)
              }
            }
          }
          for q in places {
            if pass == 1,
              completed.contains(where: {
                $0.node / 4 == v.node / 4 && $0.node / 2 != v.node / 2
                  && ($0.position - q).length < 0.46
              })
            {
              continue
            }
            // Sweep toward the next wall during an upper/lower tilt.
            // Keep the original or wider bearing if support runs out.
            let paired =
              sweepWalls == true && pass == 1
              && completed.last.map { $0.node / 2 == v.node / 2 } == true
              && (p - q).length <= 0.09 && abs(wrapped(v.yaw - yaw)) < 0.1
            var shifts = paired ? [-0.10, 0.0, -0.24, 0.24] : [0.0, -0.24, 0.24]
            if joint { shifts += [-0.45, 0.45, -0.60, 0.60] }
            if close != nil { shifts = [0] }
            for shift in shifts {
              for fraction in (close == nil ? [1.0, 0.75, 0.5] : [1.0]) {
                let candidate = RoomView(
                  node: v.node, position: q, yaw: wrapped(v.yaw + shift), pitch: v.pitch * fraction)
                if let why = rejected(candidate) {
                  rejects[why, default: 0] += 1
                  if why != "landmarks" { break }
                  unsupported = unsupported ?? v.yaw
                  continue
                }
                sparse = RoomLook.Shortage()
                if joint, let key = queuedGap, !map.open(key, lifting: false),
                  RoomLook.likely(key, from: q, room: planner, map: map),
                  RoomLook.enough(
                    RoomLook.separate(
                      ray: key.centre - q, view: candidate, field: field, lens: lens)),
                  attemptsAtCell.claim(key, from: q)
                {
                  print("ROOM_ALSO", now, key.x, key.y, key.z, q)
                }
                episodes.record(nil, at: now)
                if finishing {
                  failedSearch = nil
                  issuedAt = now
                }
                aim = candidate
                selection = i
                proof = box
                shutter = RoomShutter()
                if sweepWalls == nil { sweepWalls = Self.canSweep(first: v, admitted: q) }
                wallSweep = paired && shift == -0.10
                captureStarted = false
                best = .infinity
                progress = now + 2
                deadline =
                  now + abs(wrapped(candidate.yaw - yaw)) / rate + abs(candidate.pitch - pitch)
                  / 0.16 + FlightBudget.travel(from: p, path: [q]) + 3
                print("ROOM_OFFER", now, pass, v.node, q, candidate.yaw, candidate.pitch)
                break search
              }
            }
          }
        }
        if aim == nil {
          print("ROOM_REJECTIONS", now, rejects)
          if finishing {
            failedSearch = failedSearch ?? now
            // As in mode 3, inspect missing air between complete searches.
            // A whole cycle without admission rules out these requests
            // only. Rebuild the pairs from the cameras actually achieved.
            if now - (failedSearch ?? now) >= (close == nil ? 10.0 : 1.15) {
              if close == nil {
                for request in pending { surface.finish(request) }
                print("ROOM_INADMISSIBLE", now, pass, pending.count, rejects)
              }
              pending = []
              failedSearch = nil
              retry = now
              reason = "replan after failed admission"
              return hold
            }
            if close != nil {
              retry = now + 0.55
              reason = "recheck admission"
              return hold
            }
          }
          if !finishing && joint,
            let message = sparse.update(yaw: rejects["budget"] == nil ? unsupported : nil, now: now)
          {
            hint = message
            reason = message
            return nil
          }
          retry = now + 0.6
        }
      }
      if aim == nil {
        if finishing && close != nil {
          reason = "recheck admission"
          return hold
        }
        let missing = RoomFlight.missing(p, pending[0].position, box: box, map: map)
        return inspect(
          .unavailable, missing: missing, current: p, yaw: yaw, pitch: pitch, field: field,
          lens: lens, range: profile.gimbalRange, now: now, rate: rate, canHold: true,
          alternatives: missing.map { [Key($0)] } ?? [], camera: pose.camera?.position)
      }
    }
    guard let v = aim else { return hold }
    let delta = v.position - p
    let error = wrapped(v.yaw - yaw)
    let gap = delta.length + abs(error) + abs(v.pitch - pitch)
    if gap + 0.02 < best {
      best = gap
      progress = now + 2
    }
    let measured = max(pose.velocity?.length ?? .infinity, telemetry.velocity?.length ?? .infinity)
    let target = pitchCommand(levelTransit && delta.length > 0.09 ? 0 : v.pitch)
    if delta.length <= 0.09, abs(error) < 0.045, abs(v.pitch - pitch) < 0.04 {
      if !captureStarted {
        captureStarted = true
        // One settle window per moving camera axis, once per aim.
        let settledBy = now + (sweepWalls == true ? 4 : 2)
        deadline = max(deadline, settledBy)
        progress = max(progress, settledBy)
      }
      reason = "capture"
      if shutter.ready(time: pose.time, yaw: yaw, pitch: pitch, speed: measured) {
        let picture = RoomView(node: v.node, position: p, yaw: yaw, pitch: pitch)
        completed.append(picture)
        taken += 1
        let proposed = pending.remove(at: selection)
        if finishing {
          let gain: Int
          if close != nil {
            gain = close?.capture(picture, expected: proposed.hits) ?? 0
          } else {
            gain = pictures?.capture(picture) ?? 0
            surface.captured(proposed, actual: picture)
          }
          print("ROOM_GAIN", now, pass, gain, close?.paired.count ?? pictures?.paired.count ?? 0)
        }
        print("ROOM_PICTURE", now, pass, v.node, p, yaw, pitch)
        aim = nil
        proof = nil
      }
      return .init(phase: .hover, gimbalPitch: target)
    }
    let moving = delta.length > 0.09
    let speed =
      moving
      ? min(
        0.55, rate * max(0.25, here.range),
        sweep.speed(along: delta / delta.length, request: 0.55, in: map)) : 0
    let velocity = moving ? delta * min(1.6, speed / delta.length) : .zero
    let lateral = abs((velocity * Point(cos(yaw), 0, sin(yaw))).sum())
    let cap = min(
      wallSweep ? min(rate, 0.05) : moving ? 0.09 : rate,
      VisualGuidance.rate(lens: lens, interval: interval, lateral: lateral, depth: here.range))
    reason = moving ? "settle" : wallSweep ? "wall sweep" : abs(error) > 0.045 ? "bearing" : "pitch"
    return .init(
      phase: moving ? .explore : .turn, velocity: velocity, turn: max(-cap, min(cap, error * 3)),
      gimbalPitch: target)
  }
}
