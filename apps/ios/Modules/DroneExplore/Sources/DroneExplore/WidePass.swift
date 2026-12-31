import DroneKit
import Foundation

/// Order long strips before infill. Plan geometry suggests an aim only.
/// Each stick request still needs a live, swept clearance proof.
struct WidePass {
  let home: Point
  var lanes: [Flat] = []
  var breadcrumb: [Point]
  var returning = false
  private(set) var arrivals = 0
  var closest = Double.infinity
  var advanced = 0.0
  var strips = [Strip]()
  var observed = Detail()
  var near = false
  private var dwellGoal: Flat?
  private var dwellSince = 0.0
  var crossingFrom: Flat?
  var cameraBias = 0.0
  var broadside = false
  var triedSince: Double?
  var legStart = Point.zero
  var lastHeadingError = Double.infinity
  var centringUntil = 0.0
  var correction = Point.zero
  var descendUntil = 0.0
  var blockedSide: Flat?
  var closeHeight = 0.0
  var nextShortcut = 0.0
  var horizonUntil = 0.0
  var searchingYaw = false
  private var baselineAxis: Point?
  private var retries = 0
  private(set) var returnReason: String?
  private(set) var samplingLaunch = false
  var weakSince: Double?
  var speedRule = "clearance"
  var start = 0.0
  var previous = Point.zero
  var lastMotion = 0.0
  private var motion = MotionEvidence()
  var length = 0.0
  var turnUntil = 0.0
  var remembered = -Double.infinity
  var countdown = FlightBudget.touchdown
  var desiredHeight: Double

  init(mission: Mission, home: Point, ceiling: Double) {
    self.home = home
    breadcrumb = [home]
    desiredHeight = home.y
    replace(with: mission, ceiling: ceiling)
  }

  func atPad(_ p: Point) -> Bool {
    returning && hypot(p.x - home.x, p.z - home.z) < 0.10 && abs(p.y - home.y) < 0.4
  }

  // Preserve the survey and its outstanding strips. A failed first
  // connector should not send the next pass to the same endpoint.
  mutating func resume(at p: Point, now: Double) {
    returning = false
    retries = 0
    returnReason = nil
    baselineAxis = nil
    lanes = []
    breadcrumb = [home]
    closest = .infinity
    advanced = now
    lastMotion = now
    previous = p
    motion = MotionEvidence()
    weakSince = nil
    searchingYaw = false
    blockedSide = nil
    dwellGoal = nil
    countdown = FlightBudget.touchdown + FlightBudget.travel(from: p, path: [home])
  }

  /// A refused start is not an exhausted strip. Preserve the observed
  /// bearing and the entire route back. On the launch baseline, sample
  /// the opposite direction, still subject to both swept proofs.
  mutating func retryConnector(body: Pose, now: Double, spare: Double) -> Bool {
    guard !returning, spare.isFinite, spare > 70, retries < 2,
      now.isFinite, body.sane, let lane = lanes.first
    else { return false }
    retries += 1
    if let axis = baselineAxis { baselineAxis = -axis }
    let p = body.position
    cameraBias = wrapped(body.yaw - atan2(lane.x - p.x, p.z - lane.y))
    broadside = false
    advanced = now
    lastHeadingError = .infinity
    return true
  }

  mutating func stopSurvey(_ reason: String) {
    if !returning { returnReason = reason }
    returning = true
  }

  mutating func replace(with mission: Mission, ceiling: Double) {
    lanes = []
    strips = []
    blockedSide = nil
    near = false
    closest = .infinity
    desiredHeight = max(home.y, min(ceiling - 2.8, home.y + 8.5))
    closeHeight = min(desiredHeight, home.y + (mission.detail == .fine ? 0.8 : 1.5))
    let pitch = max(4, min(15, 1.65 * desiredHeight))
    let sorted = mission.scan.sorted {
      (mission.order.firstIndex(of: $0.id) ?? Int.max)
        < (mission.order.firstIndex(of: $1.id) ?? Int.max)
    }
    for (index, area) in sorted.enumerated() {
      let xs = area.outline.map(\.x)
      let zs = area.outline.map(\.y)
      // For nearly square parcels avoid a right-angle turn away from
      // the sweep's forward axis for negligible extra line length.
      let long = xs.max()! - xs.min()! > 1.05 * (zs.max()! - zs.min()!)
      let a = long ? xs : zs
      let b = long ? zs : xs
      let inset = min(5, (a.max()! - a.min()!) * 0.09)
      let left = a.min()! + inset
      let right = a.max()! - inset
      let lo = b.min()!
      let hi = b.max()!
      func point(_ x: Double, _ z: Double) -> Flat { long ? Flat(x, z) : Flat(z, x) }
      for close in [false, true] {
        let swath = close ? 3.5 : pitch
        // A central line starts on the best observed baseline.
        let count = max(1, min(255, Int(ceil((hi - lo) / swath)))) | 1
        let spacing = (hi - lo) / Double(count)
        for k in 0..<count {
          let row = lo + spacing * (0.5 + Double(k))
          func endpoint(_ boundary: Double) -> Flat? {
            var u = boundary
            let middle = (left + right) / 2
            let step = u < middle ? 1.0 : -1.0
            for _ in 0..<64 {
              let candidate = point(u, row)
              let centre = Point(candidate.x, close ? closeHeight : desiredHeight, candidate.y)
              if mission.allows(centre, halfExtents: .init(repeating: 1.8)) { return candidate }
              u += step
              if (u - middle) * step > 0 { break }
            }
            return nil
          }
          guard let a = endpoint(left), let b = endpoint(right), a != b else { continue }
          strips.append(Strip(start: a, end: b, width: spacing, near: close, area: index))
        }
      }
    }
  }

  mutating func choose(from p: Point, speed: Double, field: LandmarkField? = nil, lens: Lens? = nil)
  {
    // Explicit mission order breaks ties across areas. No close pass
    // may jump ahead of an outstanding wide pass.
    while lanes.isEmpty, !strips.isEmpty {
      near = !strips.contains { !$0.near }
      let index = strips.first { $0.near == near }!.area
      var best = -Double.infinity
      var winner = strips.firstIndex { $0.near == near && $0.area == index }!
      for i in strips.indices where strips[i].near == near && strips[i].area == index {
        let result = strips[i].value(from: p, observed: observed, speed: speed)
        guard let begin = result.waypoints.first else { continue }
        let leg = begin - p.flat
        if let blockedSide, (blockedSide * leg).sum() > 1 { continue }
        // Charge the transit between strips separately. Avoid skipping
        // the clear adjacent aisle to pursue a distant high-gain strip.
        var cost = result.score / (1 + (leg * leg).sum() / 80)
        if let field, let lens, let end = result.waypoints.last {
          let yaw = atan2(end.x - begin.x, begin.y - end.y)
          let view = Point(begin.x, near ? closeHeight : desiredHeight, begin.y)
          cost *= 0.5 + field.visible(from: view, yaw: yaw, pitch: -0.8, lens: lens).score
        }
        if cost > best {
          best = cost
          winner = i
          lanes = result.waypoints
        }
      }
      strips.remove(at: winner)
      if best <= 0 {
        lanes = []
      } else {
        crossingFrom = p.flat
        cameraBias = 0
        broadside = false
        legStart = p
        triedSince = nil
      }
    }
  }

  mutating func aimAcross(from p: Point, toward end: Flat) {
    // Aim the longer axis of the frame into new territory on
    // an outside strip. Flight direction stays on the proved line.
    let d = end - p.flat
    let lateral = Flat(-d.y, d.x)
    let side = ((p.flat - home.flat) * lateral).sum()
    let length = (d * d).sum().squareRoot()
    // When the strip is closer than a full view width, the
    // inward half already has parallax from the previous pass.
    // Look across the lane so the new edge stays in frame longer.
    broadside =
      !near && abs(side) > 2 * length
      && abs(side) < 2.1 * desiredHeight * length
    let bias = broadside ? 1.29 : 0.53
    cameraBias = abs(side) > 2 * length ? (side > 0 ? bias : -bias) : 0
  }

  mutating func wish(
    map: Volume, profile: DroneProfile, body: Pose, pose: PoseEstimate, remaining: Double,
    now: Double, field: LandmarkField? = nil
  ) -> FlightWish {
    samplingLaunch = false
    let p = body.position
    let age = now - pose.time
    let hover = FlightWish(phase: .hover, gimbalPitch: -0.1)
    guard let brake = profile.fullStick?.braking, brake > 0,
      map.allowsTransit(pose, at: now, profile: profile)
    else { return hover }
    let nominal =
      Point(
        hypot(profile.halfExtents.x, profile.halfExtents.z), profile.halfExtents.y,
        hypot(profile.halfExtents.x, profile.halfExtents.z)) + 0.08
    if start == 0 {
      start = now
      advanced = now
      lastMotion = now
      previous = p
    }
    if pose.source == .camera && pose.camera != nil {
      if pose.forRecovery(at: now) { remembered = pose.time }
      if pose.forBearing(at: now) {
        if searchingYaw && !returning, let goal = lanes.first {
          // Keep the recovered bearing even when it means flying sideways.
          cameraBias = wrapped(body.yaw - atan2(goal.x - p.x, p.z - goal.y))
        }
        if searchingYaw { broadside = false }
        searchingYaw = false
        weakSince = nil
      } else {
        weakSince = weakSince ?? now
        horizonUntil = now + 16
      }
    }
    if motion.moved(at: p, bound: pose.positionBound(age: age), picture: pose.time) {
      lastMotion = now
      retries = 0
    }
    if (previous - p).length > 0.8 {
      length += (previous - p).length
      previous = p
    }
    let deltaHome = p - home
    if !returning && (p - breadcrumb.last!).length > 3 { breadcrumb.append(p) }
    if returning {
      while breadcrumb.count > 1 && (p - breadcrumb.last!).length < 0.8 { breadcrumb.removeLast() }
    }
    let lowRadius = pose.sweepBound(age: age, speed: 0.1, braking: brake, wind: profile.wind)
    if !returning && now >= nextShortcut {
      nextShortcut = now + 1
      let d = p - home
      if d.length > 0 && d.length <= 90
        && map.freeTravel(
          from: home, along: d / d.length,
          halfExtents: nominal + lowRadius + 0.18, limit: d.length) == d.length
      {
        breadcrumb = [home, p]
      }
    }
    let distance = zip(breadcrumb, breadcrumb.dropFirst()).reduce((p - breadcrumb.last!).length) {
      $0 + ($1.0 - $1.1).length
    }
    let pace = min(1.2, max(0.25, length / max(1, now - start)))
    if !returning && lanes.isEmpty {
      choose(from: p, speed: pace, field: field, lens: profile.lens)
      advanced = now
    }
    countdown =
      distance / pace + FlightBudget.touchdown + abs(deltaHome.y) / 0.4 + Double(breadcrumb.count)
      * 0.5
    let searching = weakSince.map { now - $0 } ?? 0
    if !returning {
      if remaining < countdown + 32 {
        stopSurvey("strip return budget")
      } else if lanes.isEmpty {
        stopSurvey("no remaining strips")
      } else if searching > 3 && pose.forRecovery(at: now) {
        stopSurvey("strip bearing lost")
      } else if now - lastMotion > 13 {
        stopSurvey("no measured strip motion for 13 s")
      } else if now - advanced > 7 {
        if !pose.forApproach(at: now)
          || !retryConnector(body: body, now: now, spare: remaining - countdown)
        {
          stopSurvey("strip connector stalled")
        }
      }
      if returning {
        advanced = now
        closest = .infinity
      }
    }
    // DroneExplorer inspects this column with the same bounded stereo
    // approach and fresh footprint as every other launch.
    if atPad(p) { return hover }

    // Take the longest independently clear shortcut to a recorded
    // breadcrumb. A blocked corner never grants a straight-line return.
    if returning && breadcrumb.count > 1 {
      for i in 0..<(breadcrumb.count - 1) {
        let d = breadcrumb[i] - p
        let r = d.length
        guard r > 0.01, r < 90 else { continue }
        if map.freeTravel(from: p, along: d / r, halfExtents: nominal + lowRadius + 0.18, limit: r)
          == r
        {
          breadcrumb.removeSubrange((i + 1)...)
          closest = .infinity
          break
        }
      }
    }
    var goal = breadcrumb.last ?? home
    if !returning, let lane = lanes.first {
      let flat = lane - p.flat
      let run = (flat * flat).sum().squareRoot()
      if dwellGoal != lane {
        dwellGoal = lane
        dwellSince = pose.time
      }
      if run < 0.65 {
        // A moving turn is already time on this view. Do not add another
        // full stop at the end of a long strip.
        if field != nil && pose.time - dwellSince < BearingCommitment.dwell { return hover }
        dwellGoal = nil
        if lanes.count == 2 {
          aimAcross(from: p, toward: lanes[1])
        }
        arrivals += 1
        lanes.removeFirst()
        legStart = p
        triedSince = nil
        closest = .infinity
        advanced = now
        turnUntil = now + 0.5
        return hover
      }
      let wanted = near ? closeHeight : desiredHeight
      let climb = min(run, 7) * 0.16
      goal = Point(lane.x, p.y + min(max(-climb, wanted - p.y), climb) * run / min(run, 7), lane.y)
    }
    let delta = goal - p
    let range = delta.length
    guard range > 0.01 else { return hover }
    if range < closest - 0.12 {
      closest = range
      advanced = now
    }
    // First establish stereo without pivoting away from the spin
    // landmarks. Commit to a side once. A blocked baseline is a hold,
    // never permission to assume empty space or turn into a blank view.
    if !returning, field != nil, pose.forApproach(at: now), pose.camera != nil,
      length == 0, now - start < 7, (p - home).length < 0.65
    {
      samplingLaunch = true
      let side = Point(cos(body.yaw), 0, sin(body.yaw))
      let preferred = (side * delta).sum() >= 0 ? side : -side
      for v in baselineAxis.map({ [$0] }) ?? [preferred, -preferred] {
        for speed in [0.25, 0.16, 0.08] {
          let h =
            nominal + pose.sweepBound(age: age, speed: speed, braking: brake, wind: profile.wind)
          let stop = speed * (0.35 + age) + speed * speed / (2 * brake)
          let proof = max(stop, 0.16)
          guard map.freeTravel(from: p, along: v, halfExtents: h, limit: proof) == proof,
            map.freeTravel(from: p + v * proof, along: -v, halfExtents: h, limit: proof) == proof
          else { continue }
          baselineAxis = v
          return .init(phase: .explore, velocity: v * speed, gimbalPitch: -0.08)
        }
      }
      return hover
    }
    if !returning, baselineAxis != nil {
      // The first strip can be flown sideways. Keep the bearing that
      // provided the fix until the next independently planned strip.
      cameraBias = wrapped(body.yaw - atan2(delta.x, -delta.z))
      baselineAxis = nil
      advanced = now
    }
    // A camera need not turn through 180 degrees when backing up
    // through a freshly mapped lane. Keep observing the same landmarks.
    let bearing = atan2(delta.x, -delta.z) + (returning ? 0 : cameraBias)
    let angle =
      hypot(delta.x, delta.z) > 1 && !(returning && abs(wrapped(bearing - body.yaw)) > 2.65)
      ? bearing : body.yaw
    // Give re-lock priority over nominal lane yaw. Alternating the
    // two commands leaves the camera oscillating above featureless turf.
    if !returning && searching > 0.95 && pose.forRecovery(at: now) {
      searchingYaw = true
      return .init(phase: .turn, turn: 0.84, gimbalPitch: -0.22)
    }
    let turn = pose.forRecovery(at: now) ? wrapped(angle - body.yaw) : 0
    if abs(turn) > 0.12 || now < turnUntil {
      if abs(turn) < lastHeadingError - 0.08 {
        advanced = now
        lastHeadingError = abs(turn)
      }
      return .init(phase: .turn, turn: max(-0.85, min(0.85, turn * 1.5)), gimbalPitch: -0.08)
    }
    lastHeadingError = .infinity
    if triedSince == nil { triedSince = now }
    var direction = delta / range
    func limit(_ v: Point) -> Double {
      var best = 0.0
      // The same stop and age model as the guard. Only quote a speed
      // when its uncertainty radius fits the entire stopping prism.
      for requested in [profile.speedCap, 2.4, 2.1, 1.8, 1.5, 1.2, 1.0, 0.8, 0.5, 0.3, 0.15, 0.06] {
        let clearance = pose.sweepBound(
          age: age, speed: requested, braking: brake, wind: profile.wind)
        let proof = min(
          range, requested * (0.35 + age) + requested * requested / (2 * brake) + 0.05)
        // Leave room for the uncertainty increase if the next look
        // down loses a landmark. Only outbound planning spends this
        // smaller envelope. The guard proves the actual return afresh.
        let relock = !returning && horizonUntil > 0 ? (pose.forBearing(at: now) ? 0.29 : 0.12) : 0.0
        let bound = pose.positionBound(age: age)
        let buffer = max(relock, bound > 0.20 ? bound : 0)
        let free = map.freeTravel(
          from: p, along: v, halfExtents: nominal + clearance + buffer, limit: proof)
        guard free > 0 else { continue }
        best = max(
          best,
          pose.motionLimit(
            age: age, clearance: clearance, travel: free, braking: brake,
            cap: profile.speedCap, wind: profile.wind))
        if best >= min(requested, profile.speedCap * pose.confidence) - 1e-6 { break }
      }
      return best
    }
    // Oblique stereo produces a wedge of proved air. After flying
    // out along its upper edge, the reverse leg can no longer climb.
    // Follow the roof of that wedge back down while there is room to
    // do so. Hold the correction through at least one braking interval.
    if !returning && !near && desiredHeight > home.y + 1.5 && pose.source == .camera {
      let up = Point(0, 1, 0)
      let box = nominal + lowRadius
      if now >= descendUntil,
        map.freeTravel(from: p, along: up, halfExtents: box, limit: 1.5) < 1.44,
        map.freeTravel(from: p, along: -up, halfExtents: box, limit: 2) >= 1.92
      {
        descendUntil = now + 1.8
      }
      if now < descendUntil {
        direction.y = -0.24
        direction /= direction.length
      }
    }
    var speed = limit(direction)
    if !returning && direction.y > 0 && speed < 0.45 {
      let level = Point(direction.x, 0, direction.z)
      let v = level / level.length
      let other = limit(v)
      if other > speed {
        speed = other
        direction = v
      }
    }
    // Count only actual attempts to progress. A slow turn or an
    // initial cautious lift says nothing about the next swath.
    let pinched =
      now - max(advanced, triedSince ?? now) > 1.2 && now - lastMotion > 3 && speed < 0.38
    if !returning && lanes.count == 1 && range > 4 && pose.source == .camera {
      // A narrow side or overhead beam may limit speed long before it
      // obstructs the lane. Centre within the measured cross-section,
      // and prove the diagonal with the same brake test as straight travel.
      if now >= centringUntil {
        correction = .zero
        if speed < 0.85 {
          let outward = Point(-direction.z, 0, direction.x)
          let side = outward / max(0.01, outward.length)
          func space(_ v: Point) -> Double {
            map.freeTravel(from: p, along: v, halfExtents: nominal + lowRadius, limit: 1.6)
          }
          let lateral = space(side) - space(-side)
          let vertical = space(Point(0, 1, 0)) - space(Point(0, -1, 0))
          if abs(lateral) > 0.65 { correction += side * (lateral > 0 ? 0.25 : -0.25) }
          if vertical < -0.65 && now >= descendUntil { correction.y -= 0.18 }
        }
        centringUntil = now + 1.5
      }
      if correction != .zero {
        let adjusted = direction + correction
        let unit = adjusted / adjusted.length
        let curved = limit(unit)
        if curved > 0 && curved >= speed * 0.8 {
          speed = curved
          direction = unit
        }
      }
    }
    // A projected corner can be closed at cruise height even when
    // there is a full lower corridor. Move vertically first in that
    // case, then retry the same long leg.
    if !returning && !near && pose.forApproach(at: now) && speed < 0.32
      && desiredHeight > home.y + 1.5,
      map.freeTravel(
        from: p, along: Point(0, -1, 0), halfExtents: nominal + lowRadius + 0.25, limit: 1.5) == 1.5
    {
      let down = Point(0, -1, 0)
      let descent = min(0.5, limit(down))
      if descent > speed {
        speed = descent
        direction = down
        descendUntil = now + 1.8
      }
    }
    if !returning && pinched && speed == 0 && (legStart - p).length > 4 && lanes.count == 1 {
      lanes = []
      advanced = now
      closest = .infinity
      return hover
    }
    if !returning, pinched, lanes.count == 2 {
      // Survey along the usable side of a blocked connector. Ignore
      // a phantom diagonal through the next bank of equipment.
      let across = lanes[1] - lanes[0]
      let end = lanes[1]
      let aim = abs(across.x) > abs(across.y) ? Flat(end.x, p.z) : Flat(p.x, end.y)
      let axis = across / (across * across).sum().squareRoot()
      let step = Flat(-axis.y, axis.x)
      let crossed = ((p.flat - (crossingFrom ?? p.flat)) * step).sum()
      let toward = ((lanes[0] - p.flat) * step).sum()
      blockedSide = toward > 0 ? step : -step
      legStart = p
      triedSince = nil
      if abs(crossed) < 2.25 {
        lanes = []
      } else {
        aimAcross(from: p, toward: aim)
        lanes = [aim]
      }
      closest = .infinity
      advanced = now
      return hover
    }
    if returning && speed < 0.1 && hypot(delta.x, delta.z) > 0.15 {
      let level = Point(delta.x, 0, delta.z)
      let horizontal = level / level.length
      let alternative = limit(horizontal)
      if alternative > speed {
        direction = horizontal
        speed = alternative
      }
    }
    if pose.source == .camera && !pose.forRecovery(at: now) {
      // Broad visual support may continue a measured lane only. Do
      // not spend it on a vertical approach, capture or a pivot.
      let flat = Point(direction.x, 0, direction.z)
      guard !near, flat.length > 0.1 else { return hover }
      direction = flat / flat.length
      speed = min(0.35, limit(direction))
    }
    if pose.source == .gps {
      let horizontal = Point(direction.x, 0, direction.z)
      guard horizontal.length > 0.1 else { return hover }
      direction = horizontal / horizontal.length
      speed = limit(direction)
      guard
        map.preservesClearance(
          from: p, to: p + direction * max(0.5, speed), halfExtents: nominal + lowRadius,
          provedBy: remembered)
      else { return hover }
    }
    // Preserve the last landmark view. Only the same aged, camera
    // swept stop is allowed when crossing a weakly textured patch.
    if searching > 0 {
      speedRule = "confidence"
      return .init(
        phase: returning ? .goHome : .explore, velocity: direction * min(speed, 0.35),
        gimbalPitch: !returning && searching < 0.35 && speed > 0.35 ? -1.1 : -0.14)
    }
    let cycle = (now - start).truncatingRemainder(dividingBy: 8)
    let overview = now < horizonUntil ? 0.43 : min(1.24, 0.58 + (p.y - home.y) * 0.09)
    let homePitch = deltaHome.length < 4 ? profile.gimbalRange.lowerBound : -0.85
    let pitch: Double
    if returning {
      pitch = homePitch
    } else if speed < 0.2 {
      pitch = -0.08
    } else if broadside && now >= horizonUntil {
      pitch = -0.82
    } else {
      // Only lift the camera for another forward depth pair where
      // the next few seconds of transit are not already mapped.
      let probe =
        cycle < 1.8
        && map.freeTravel(
          from: p, along: direction, halfExtents: nominal + lowRadius,
          limit: 4) < 4
      pitch = probe ? -0.08 : near ? -1.30 : -overview
    }
    let move = min(speed, range * 1.2)
    speedRule = move < speed ? "standoff" : "clearance"
    return .init(
      phase: returning ? .goHome : .explore, velocity: direction * move, gimbalPitch: pitch)
  }
}

/// Estimate pace on long chords, but recognize slow progress as soon
/// as two distinct pictures give disjoint position uncertainty balls.
struct MotionEvidence {
  private var origin: Point?
  private var error = 0.0
  private var last = -Double.infinity

  mutating func moved(at p: Point, bound: Double, picture: Double) -> Bool {
    guard p.sane, bound.isFinite, bound >= 0, picture.isFinite, picture > last else { return false }
    last = picture
    if let origin, (p - origin).length <= max(Key.size, error + bound) { return false }
    let moved = origin != nil
    origin = p
    error = bound
    return moved
  }
}
