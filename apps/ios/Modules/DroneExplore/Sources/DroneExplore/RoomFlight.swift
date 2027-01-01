import DroneKit
import Foundation

/// Simulation only. A camera proposal never becomes a motion request until
/// this picture, its reverse sweep and the independent pad route all agree.
struct RoomFlight {
  let planner: RoomTour
  var revised: RoomPass?
  var corridor = RoomCorridor()
  private var quote = RoomCorridor(kind: "quote")
  var sketch: RoomSketch
  var pending: [RoomView]
  var completed = [RoomView]()
  var pass = 1
  var reason = "proof"
  var serial = 0
  var aim: RoomView?
  private var deadline = 0.0
  private var stalled = 0.0
  private var best = Double.infinity
  private var lastImage: (Double, Double, Double)?
  private var tried = Set<Int>()
  private var look = 0
  private var witness = [(Point, Double)]()
  private var obstruction: Point?
  private var probe = false
  private var blockedSince: Double?
  private var recovering = false
  private var recoveryTilt: Double?
  private var tiltUntil = 0.0
  private var admitted: Point?
  private var chosen = 0
  private var ready: Double?
  private var grouped = false
  private var bands = [RoomView]()
  private var sweeping = false
  private var overview = [RoomView]()

  init(planner: RoomTour, sketch: RoomSketch, map: Volume) {
    self.planner = planner
    self.sketch = sketch
    pending = planner.plan(sketch, map: map)?.views ?? []
    print("ROOM_PLAN", pending.count)
  }

  static func reversible(_ a: Point, _ b: Point, home: Point, map: Volume, box: Point) -> Bool {
    map.clear(a, b, box) && map.clear(b, a, box) && map.clear(a, home, box)
      && map.clear(b, home, box)
  }

  /// A scheduling target only. Authorisation remains with Volume.clear.
  static func missing(_ p: Point, _ q: Point, box: Point, map: Volume) -> Point? {
    let count = max(1, Int(ceil((q - p).length / (Key.size / 2))))
    for step in 0...count {
      let centre = p + (q - p) * (Double(step) / Double(count))
      let low = Key(centre - box)
      let high = Key(centre + box)
      for x in low.x...high.x {
        for y in low.y...high.y {
          for z in low.z...high.z {
            let k = Key(x, y, z)
            if map.state(k) != .free { return k.centre }
          }
        }
      }
    }
    return nil
  }

  static func supports(
    _ view: RoomView, from p: Point, yaw: Double, pitch: Double,
    field: LandmarkField, lens: Lens
  ) -> Bool {
    let turn = wrapped(view.yaw - yaw)
    let steps = max(
      1,
      Int(
        ceil(max((view.position - p).length / 0.3, abs(turn) / 0.25, abs(view.pitch - pitch) / 0.2))
      ))
    for i in 0...steps {
      let f = Double(i) / Double(steps)
      guard
        field.visible(
          from: p + (view.position - p) * f, yaw: yaw + turn * f,
          pitch: pitch + (view.pitch - pitch) * f, lens: lens
        ).established
      else { return false }
    }
    return true
  }

  // Offsets relative to the suspect cell. A longer ray on the same line
  // cannot supply another crossing. Only Volume owns the reopening vote.
  static func independent(_ offset: Point, bound: Double, previous: [(Point, Double)]) -> Bool {
    guard (0..<0.08).contains(bound), offset.length > 0 else { return false }
    return previous.allSatisfy { prior, error in
      offset.cross(prior).length > (Key.size + bound + error) * max(offset.length, prior.length)
    }
  }

  mutating func observe(_ depth: DepthView) {
    sketch.observe(depth)
    revised?.observe(depth)
    guard let q = obstruction, let error = depth.positionBound, depth.camera.sane,
      (1...8192).contains(depth.width), (1...8192).contains(depth.height),
      depth.metres.count == depth.width * depth.height
    else { return }
    let offset = depth.camera.position - q
    let front = depth.camera.rotate(Point(0, 0, -1))
    let z = -(offset * front).sum()
    guard z > 0.95 * offset.length else { return }
    let u = depth.lens.cx - depth.lens.fx * (offset * depth.camera.rotate([1, 0, 0])).sum() / z
    let v = depth.lens.cy + depth.lens.fy * (offset * depth.camera.rotate([0, 1, 0])).sum() / z
    guard (0..<1).contains(u), (0..<1).contains(v) else { return }
    let ray = Double(
      depth.metres[Int(u * Double(depth.width)) + depth.width * Int(v * Double(depth.height))])
    if ray.isFinite, ray > z + error + Key.size / 2,
      Self.independent(offset, bound: error, previous: witness)
    {
      witness.append((offset, error))
    }
  }

  mutating func skip(_ why: String, now: Double) {
    if revised != nil {
      revised?.skip(why, now: now)
      return
    }
    print("ROOM_SKIP", now, why, chosen)
    if sweeping {
      if why != "landmarks" {
        let node = aim?.node
        bands.removeAll { $0.node == node }
      }
      sweeping = false
    } else {
      tried.insert(chosen)
    }
    aim = nil
    reason = why
  }

  mutating func next(
    survey: Survey, pose: PoseEstimate, telemetry: Telemetry,
    body: Pose, now: Double, remaining: Double, interval: Double, minimum: Point
  ) -> FlightWish? {
    quote.sample(map: survey.volume, p: body.position, home: planner.home, box: minimum, now: now)
    if let sweep = BrakeSweep(
      pose: pose, telemetry: telemetry, profile: planner.profile, launch: survey.volume.launch,
      now: now)
    {
      var station = sweep.stationBox(speed: 0.05)
      for i in 0..<3 { station[i] = max(station[i], minimum[i]) }
      corridor.sample(
        map: survey.volume, p: body.position, home: planner.home, box: station, now: now)
    }
    if revised != nil {
      let wish = revised?.request(
        planner: planner, sketch: sketch, survey: survey, pose: pose, telemetry: telemetry,
        body: body, now: now, remaining: remaining, interval: interval, minimum: minimum)
      reason = revised?.reason ?? "hold"
      serial = revised?.serial ?? serial
      aim = revised?.aim
      return wish
    }
    let p = body.position
    let yaw = body.yaw
    let map = survey.volume
    let home = planner.home
    let profile = planner.profile
    let hold = FlightWish(phase: .hover)
    let age = now - min(telemetry.receivedAt, pose.time)
    let bound = pose.positionBound(age: age)
    guard pose.forApproach(at: now), let camera = pose.camera, camera.sane,
      let pitch = telemetry.gimbalPitch, profile.gimbalRange.contains(pitch),
      let sweep = BrakeSweep(
        pose: pose, telemetry: telemetry, profile: profile, launch: map.launch, now: now)
    else {
      reason = "approach"
      return nil
    }
    var box = sweep.stationBox(speed: 0.05)
    for axis in 0..<3 { box[axis] = max(box[axis], minimum[axis]) }
    let back = FlightBudget.travel(from: p, path: [home]) + FlightBudget.touchdown
    let rate = min(
      0.68, VisualGuidance.rate(lens: profile.lens, interval: interval, lateral: 0, depth: 1))
    guard box.sane, rate > 0, remaining > back + 50 else {
      reason = "reserve"
      return nil
    }
    let old = lastImage
    lastImage = (pose.time, yaw, pitch)
    func price(_ v: RoomView) -> Double {
      abs(wrapped(v.yaw - yaw)) / rate + abs(v.pitch - pitch) / 0.16 + 3
    }
    func rejection(_ v: RoomView) -> String? {
      let q = v.position
      let d = q - p
      guard profile.gimbalRange.contains(v.pitch),
        FlightBudget.canSurvey(
          remaining: remaining - price(v), returnSeconds: back,
          detour: FlightBudget.travel(from: p, path: [q]))
      else { return "budget" }
      guard Self.reversible(p, q, home: home, map: map, box: box) else { return "proof" }
      if d.length > 0.09 {
        guard map.stationError(at: q, currentBound: bound) <= 2 * Key.size,
          map.canSeePassage(from: q, through: p, home: home),
          map.canSeePassage(from: q, through: (p + q) / 2, home: home)
        else { return "precision" }
        guard sweep.speed(along: d / d.length, request: 0.05, in: map) > 0 else { return "brake" }
      }
      guard
        Self.supports(
          RoomView(node: v.node, position: p, yaw: v.yaw, pitch: v.pitch),
          from: p, yaw: yaw, pitch: pitch, field: survey.landmarks, lens: profile.lens),
        Self.supports(
          v, from: p, yaw: v.yaw, pitch: v.pitch, field: survey.landmarks, lens: profile.lens),
        Self.supports(
          v, from: home, yaw: v.yaw, pitch: v.pitch, field: survey.landmarks, lens: profile.lens)
      else { return "landmarks" }
      return nil
    }

    // At admission use the complete worst-direction station box. While
    // following that same leg retain it, increase for fresh uncertainty,
    // and price actual velocity and cross drift with BrakeSweep each tick.
    let admission = box
    let currentSupport = survey.landmarks.visible(
      from: p, yaw: yaw, pitch: pitch, lens: profile.lens)
    // No translation or yaw on a blind bearing. A bounded gimbal-only
    // recovery still needs a strong fix, a stationary box and a way back.
    if !currentSupport.established {
      if !recovering {
        if aim != nil { skip("landmarks", now: now) }
        recovering = true
        tiltUntil = now + min(10, remaining - back - 50)
      }
      guard now < tiltUntil else {
        reason = "landmark recovery"
        return nil
      }
      reason = "recover bearing"
      guard map.clear(p, home, box) else { return hold }
      // Recheck after yaw coast. The nearest supported pitch need not
      // be level, and may have moved since the last delivered picture.
      func supported(_ target: Double) -> Bool {
        profile.gimbalRange.contains(target)
          && survey.landmarks.visible(from: p, yaw: yaw, pitch: target, lens: profile.lens)
            .established
      }
      if recoveryTilt.map(supported) != true {
        var best = Double.infinity
        recoveryTilt = nil
        for i in -28...20 {
          let target = Double(i) * 0.05
          let cost = abs(target - pitch) + abs(target) * 0.25
          if cost < best && supported(target) {
            best = cost
            recoveryTilt = target
          }
        }
        serial += 1
      }
      guard let recoveryTilt else { return hold }
      return .init(phase: .hover, gimbalPitch: recoveryTilt)
    }
    recovering = false
    recoveryTilt = nil
    if let v = aim {
      if let admitted {
        let current = pose.sweepBound(
          age: age, speed: 0.05, braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
        let radius = hypot(profile.halfExtents.x, profile.halfExtents.z)
        let baseline = Point(radius, profile.halfExtents.y, radius) + 0.08 + current
        for i in 0..<3 { box[i] = max(admitted[i], minimum[i], baseline[i]) }
      }
      if now > deadline || now > stalled {
        skip(reason, now: now)
      } else if let why = rejection(v) {
        let since = blockedSince ?? now
        blockedSince = since
        if now - since < 1 {
          reason = why
          return .init(phase: .hover, gimbalPitch: v.pitch)
        }
        skip(why, now: now)
      } else {
        blockedSince = nil
      }
    }
    if aim == nil {
      box = admission
      if !map.clear(p, home, box) {
        let since = blockedSince ?? now
        blockedSince = since
        reason = "pad proof"
        if now - since < 2 { return hold }
        print("ROOM_PAD", now, box, map.fits(p, box), map.fits(home, box))
        return nil
      }
      if pending.isEmpty && bands.isEmpty {
        print("ROOM_END", now, pass, completed.count)
        guard !completed.isEmpty || !overview.isEmpty,
          let more = planner.plan(sketch, map: map, detailAfter: completed),
          !more.views.isEmpty, remaining > back + 55
        else {
          reason = "complete"
          return nil
        }
        pending = more.views
        pass += 1
      }
      var rejects = [String: Int]()
      func start(_ view: RoomView, index: Int, proof: Bool) {
        aim = view
        admitted = box
        blockedSince = nil
        probe = proof
        chosen = index
        serial += 1
        best = .infinity
        stalled = now + 2
        deadline = now + price(view) + FlightBudget.travel(from: p, path: [view.position])
        if !rejects.isEmpty { print("ROOM_REJECTIONS", rejects) }
        print("ROOM_OFFER", now, pass, index, view.position, view.yaw, view.pitch, proof)
      }
      // The full tour may price dozens of translations through as-yet
      // unseen corners. First regroup those directions at well-separated
      // proved stations, then re-cover the outstanding patches.
      if !grouped {
        if ready == nil { ready = now + 0.5 }
        if let ready, now < ready {
          reason = "settle launch"
          return hold
        }
        let stations = planner.groups(pending) { q in
          guard Self.reversible(p, q, home: home, map: map, box: box),
            map.stationError(at: q, currentBound: bound) <= 2 * Key.size
          else { return false }
          return (0..<12).filter { k in
            survey.landmarks.visible(
              from: q, yaw: Double(k) * Double.pi / 6, pitch: 0, lens: profile.lens
            ).established
          }.count >= 9
        }
        if !stations.isEmpty {
          print("ROOM_GROUPS", stations.map(\.position))
          var tilt = pitch
          for station in stations {
            bands += station.sweep(start: yaw, pitch: tilt)
            tilt = tilt < 0 ? 0.43 : -0.43
          }
        }
        grouped = true
      }
      while let arc = bands.first {
        let travelling = (arc.position - p).length > 0.16
        for fraction in [1.0, 0.75, 0.5, 0.25, 0.0, -0.5] {
          let candidate = RoomView(
            node: arc.node, position: travelling ? arc.position : p,
            yaw: arc.yaw, pitch: arc.pitch * fraction)
          if let why = rejection(candidate) {
            rejects[why, default: 0] += 1
            if why != "landmarks" { break }
            continue
          }
          sweeping = true
          start(candidate, index: -1, proof: false)
          bands.removeFirst()
          break
        }
        if aim != nil { break }
        bands.removeFirst()
      }
      // Preserve tour order among feasible views. Retry blocked views
      // from the new baseline before shortening any candidate.
      search: for scale in [1.0, 0.75, 0.5, 0.25] {
        if aim != nil { break }
        for i in pending.indices where !tried.contains(i) {
          let v = pending[i]
          let q = home + (v.position - home) * scale
          let candidate = RoomView(
            node: v.node, position: q, yaw: v.yaw, pitch: v.pitch, hits: v.hits)
          if let why = rejection(candidate) {
            rejects[why, default: 0] += 1
            continue
          }
          start(candidate, index: i, proof: false)
          break search
        }
      }
      if aim == nil {
        print("ROOM_WAIT", now, box, map.fits(p, box), map.fits(home, box), rejects, witness.count)
        guard let i = pending.indices.first(where: { !tried.contains($0) }) else {
          reason = "no admitted leg"
          return nil
        }
        let destination = pending[i].position
        guard
          let q = Self.missing(p, destination, box: box, map: map)
            ?? Self.missing(destination, home, box: box, map: map)
        else {
          tried.insert(i)
          reason = "reorder"
          return hold
        }
        if obstruction != q {
          obstruction = q
          witness = []
          look = 0
        }
        if look >= 3 {
          tried.insert(i)
          reason = "reorder"
          return hold
        }
        let d = q - p
        let right = Point(-d.z, 0, d.x)
        var places = [p]
        if look > 0 && witness.isEmpty {
          tried.insert(i)
          reason = "depth bound"
          return hold
        }
        if look > 0, right.length > 0, !witness.isEmpty {
          let side = right * (0.36 / right.length)
          places = [p + side, p - side]
        }
        for place in places {
          let delta = q - place
          guard delta.length > 0.1,
            place == p || Self.independent(place - q, bound: bound, previous: witness)
          else { continue }
          let v = RoomView(
            node: -1, position: place, yaw: atan2(delta.x, -delta.z),
            pitch: asin(delta.y / delta.length))
          guard rejection(v) == nil else { continue }
          start(v, index: i, proof: true)
          break
        }
        look += 1
        if aim == nil {
          reason = "proof"
          return hold
        }
      }
    }
    guard let v = aim else { return hold }
    let delta = v.position - p
    let turn = wrapped(v.yaw - yaw)
    let distance = delta.length
    let cost = distance + abs(turn) + abs(v.pitch - pitch)
    if cost + 0.02 < best {
      best = cost
      stalled = now + 2
    }
    let align = distance > 0.09 && abs(turn) > 0.18
    let moving = distance > 0.09 && !align
    if sweeping && distance <= 0.12 && abs(turn) < 0.24 && abs(v.pitch - pitch) < 0.09 {
      overview.append(RoomView(node: v.node, position: p, yaw: yaw, pitch: pitch))
      sweeping = false
      aim = nil
      reason = "overview"
      if bands.isEmpty {
        print("ROOM_BANDS", now, overview.count)
        if let remaining = planner.plan(sketch, map: map, coveredBy: overview) {
          pending = remaining.views
        }
      } else if bands.first?.node == v.node && abs((bands.first?.pitch ?? 0) - v.pitch) < 0.12 {
        return .init(phase: .turn, turn: max(-rate, min(rate, turn * 4)), gimbalPitch: v.pitch)
      }
      return .init(phase: .hover, gimbalPitch: v.pitch)
    }
    if !sweeping, !moving, abs(turn) < 0.05, abs(v.pitch - pitch) < 0.04 {
      reason = probe ? (look > 1 ? "second look" : "proof") : "capture"
      if let old, pose.time > old.0, let visual = pose.velocity, let fc = telemetry.velocity {
        let spin = (abs(wrapped(yaw - old.1)) + abs(pitch - old.2)) / (pose.time - old.0)
        if PicturePrice(focal: 3840 * profile.lens.fx, exposure: 1.0 / 120).smear(
          depth: 0.5,
          lateral: max(visual.length, fc.length), angular: spin) <= 1
        {
          if !probe {
            completed.append(
              RoomView(node: v.node, position: p, yaw: yaw, pitch: pitch, hits: v.hits))
            pending.remove(at: chosen)
            tried = []
            look = 0
          }
          aim = nil
        }
      }
      return .init(phase: .hover, gimbalPitch: v.pitch)
    }
    reason = moving ? "settle" : abs(turn) > 0.05 ? "bearing" : "pitch"
    let depth = survey.landmarks.visible(from: p, yaw: yaw, pitch: pitch, lens: profile.lens).range
    // The complete bidirectional corridor and station remain proved
    // above. Price the faster transient on its actual forward and reverse
    // braking lengths, including both measured velocities. DriftControl
    // repeats this for the final, possibly corrected, direction.
    var speed = moving ? sweep.speed(along: delta / distance, request: 0.55, in: map) : 0
    speed = min(speed, max(0.25, depth) * rate)
    let velocity = moving ? delta * min(1.6, speed / distance) : .zero
    let lateral = abs((Point(cos(yaw), 0, sin(yaw)) * velocity).sum())
    let cap = min(
      moving ? 0.09 : rate,
      VisualGuidance.rate(lens: profile.lens, interval: interval, lateral: lateral, depth: depth))
    return .init(
      phase: moving ? .explore : .turn, velocity: velocity,
      turn: max(-cap, min(cap, turn * (sweeping ? 4 : 2))), gimbalPitch: v.pitch)
  }
}
