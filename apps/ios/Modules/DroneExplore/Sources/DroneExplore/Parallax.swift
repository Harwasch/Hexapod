import DroneKit
import Foundation

/// Plan a second view of a measured surface. Motion still goes through
/// the current map, DriftControl, the brake sweep and FlightGuard.
struct ParallaxLeg {
  let start: Point
  let end: Point
  let aim: Point
  let pitch: Double
  let speed: Double
  let score: Double
  let samples: [Point]
  let corridor: MotionPrice
  var bearing: Double? = nil

  var axis: Point { (end - start) / (end - start).length }

  // Recheck the priced corridor against the latest map. Live momentum
  // belongs to the immediate brake proof, not a new destination search.
  func stillOpen(in map: Volume) -> Bool {
    corridor.permits(from: start, to: end, in: map)
  }
  static let arrival = 0.055
  static let angle = 15 * Double.pi / 180
  static let yawRate = 0.09

  /// Estimate where the bottom-centre ray's floor band starts, measured
  /// across the leg. Leave one voxel for rounding at the corridor face.
  /// This only ranks photographs. Oblique edge rays, slope and a change
  /// in depth quality can still close a leg and must still be honoured.
  static func floorPitch(
    lens: Lens, height: Double, half: Double, relative: Double, bound: Double
  ) -> Double {
    guard height.isFinite, height > bound, half.isFinite, half > 0,
      (0...0.25).contains(relative), bound.isFinite, bound >= 0,
      lens.calibrated, (0.04...10).contains(lens.fy), (0...1).contains(lens.cy)
    else { return 0 }
    let lower = atan((1 - lens.cy) / lens.fy)
    let edge = atan2((height - bound) * (1 - 2 * relative), half + Key.size + bound)
    return max(-0.31, min(0, lower - edge))
  }

  // Sine rule in the triangle formed by the object and the two optical
  // centres. A perpendicular step needs R tan(15°), not a fixed distance.
  static func baseline(ray: Point, along unit: Point) -> Double? {
    guard ray.sane, ray.length >= 0.35, unit.sane, abs(unit.length - 1) < 1e-6 else {
      return nil
    }
    let cosine = (unit * ray).sum() / ray.length
    guard abs(cosine) <= 0.55 else { return nil }
    return ray.length * sin(angle) / sin(acos(cosine) + angle)
  }

  static func seconds(length: Double, speed: Double, turn: Double, tilt: Double) -> Double {
    // Two fresh still readings, control delivery and endpoint settling.
    // Yaw and pitch run concurrently with translation.
    0.1 + 0.35 + 0.35 + max(length / speed, abs(turn) / yawRate, abs(tilt) / 0.35)
  }

  func steering(from p: Point, yaw: Double) -> Double {
    let d = aim - p
    let delta = wrapped((bearing ?? atan2(d.x, -d.z)) - yaw)
    return min(Self.yawRate, max(-Self.yawRate, delta))
  }
}

/// Keep photographic predictions separate from observed depth, the reported
/// coverage and the safety map. No inferred surface is ever marked free.
struct Parallax {
  private(set) var seen = [Key: Sight]()
  private var lastPicture = -Double.infinity
  private var nextSearch = -Double.infinity
  private(set) var active: ParallaxLeg?
  private var lastEnd: Point?
  private var lastAxis: Point?
  private var settledUntil = -Double.infinity
  var spread = MotionSpread()
  private(set) var circuit = RoomCircuit()
  private var completed = 0
  private var reported = false
  private(set) var began = false
  private(set) var offered = -Double.infinity

  mutating func commit(_ leg: ParallaxLeg, now: Double) {
    active = leg
    offered = now
    began = false
    LegEvent(
      time: now, event: leg.samples.isEmpty ? "relocate" : "offer",
      position: leg.start, target: leg.end, speed: leg.speed,
      box: leg.corridor.box, margin: leg.corridor.margin, stop: leg.corridor.stop).record()
  }

  mutating func granted(at time: Double) {
    guard !began, let leg = active, time >= offered else { return }
    began = true
    LegEvent(time: time, event: "begin", target: leg.end).record()
  }

  func cooling(at time: Double) -> Bool { time < settledUntil }

  func opposes(_ direction: Point, at time: Double) -> Bool {
    guard let lastAxis, time < settledUntil, direction.length > 0 else { return false }
    return (direction * lastAxis).sum() < -0.7 * direction.length
  }

  mutating func finish(at time: Double, reason: String = "finish") {
    guard let leg = active else { return }
    LegEvent(time: time, event: reason, target: leg.end).record()
    if reason == "finish" { completed += 1 }
    lastEnd = leg.start
    lastAxis = leg.axis
    // DriftControl will require fresh still readings for a replacement.
    // A refusal has already cost two seconds without a photograph.
    settledUntil = reason == "blocked for two seconds" ? time : time + DriftControl.timeout
    active = nil
    began = false
  }

  mutating func exposure(_ camera: Pose, picture: Double, lens: Lens, survey: Survey) {
    circuit.refresh(survey, after: completed)
    circuit.observe(camera, picture: picture, lens: lens, map: survey.volume)
  }

  mutating func observe(camera: Pose, picture: Double, lens: Lens) {
    guard let active, picture.isFinite, picture > lastPicture, camera.sane else { return }
    lastPicture = picture
    let front = camera.rotate([0, 0, -1])
    let right = camera.rotate([1, 0, 0])
    let up = camera.rotate([0, 1, 0])
    for point in active.samples {
      let r = point - camera.position
      guard point.sane, r.length >= 0.35,
        Self.visible(r, front: front, right: right, up: up, lens: lens) else { continue }
      let key = Key(point)
      if seen.count >= 8192 { seen.removeAll(keepingCapacity: true) }
      seen[key, default: Sight(direction: r / r.length)].see(r / r.length)
    }
  }

  static func visible(_ r: Point, front: Point, right: Point, up: Point, lens: Lens) -> Bool {
    let z = (r * front).sum()
    guard z > 0 else { return false }
    let u = lens.cx + lens.fx * (r * right).sum() / z
    let v = lens.cy - lens.fy * (r * up).sum() / z
    return (0.02...0.98).contains(u) && (0.02...0.98).contains(v)
  }

  // Sample positive returns in front of the current camera. Use the
  // measured terrain, including the initial spin, for upward-facing patches
  // even when new depth needs motion to bootstrap. Reject occluded rays.
  private func subjects(
    from p: Point, yaw: Double, survey: Survey
  ) -> [(point: Point, weight: Double)] {
    let map = survey.volume
    var hits = [(Point, Double)]()
    var used = Set<Key>()
    let front = Point(sin(yaw), 0, -cos(yaw))
    let right = Point(cos(yaw), 0, sin(yaw))
    func add(_ point: Point, _ weight: Double) {
      let key = Key(point)
      guard used.insert(key).inserted, map.scans(point), seen[key]?.covered != true,
        survey.sightings[key]?.covered != true else { return }
      hits.append((point, weight))
    }
    for i in -5...5 {
      let direction = front + right * (Double(i) * 0.12)
      for slope in [0.86, 0.74, 0.63, 0.52, 0.40, 0.24, 0.08, -0.06] {
        let ray = direction - Point(0, slope, 0)
        for n in 4...49 {
          let sample = p + ray * (Double(n) * Key.size / 2)
          let cell = Key(sample)
          if let ground = map.terrain[cell.column], ground.isFinite,
            abs(sample.y - ground) < Key.size, slope > 0
          {
            add(Point(cell.centre.x, ground, cell.centre.z), 2)
            break
          }
          if map.state(cell) == .solid {
            if let hit = survey.surfaces.point(at: cell) { add(hit, 1) }
            break
          }
        }
      }
    }
    return hits
  }

  static func unobstructed(_ p: Point, _ q: Point, map: Volume) -> Bool {
    let ray = q - p
    let length = ray.length
    guard length > 0.35 else { return false }
    var t = 0.32
    while t < length - 0.24 {
      if map.state(Key(p + ray * (t / length))) == .solid { return false }
      t += Key.size / 2
    }
    return true
  }

  mutating func best(
    pose: PoseEstimate, packet: Telemetry, profile: DroneProfile, now: Double, survey: Survey,
    box: Point, back: Point, remaining: Double, price: Double, excluded: [Point], home: Point? = nil
  ) -> ParallaxLeg? {
    let lens = profile.lens
    let map = survey.volume
    guard now.isFinite, now >= nextSearch, pose.forApproach(at: now),
      let body = pose.body, body.sane, let camera = pose.camera, camera.sane,
      let packetYaw = packet.attitude?.y, packetYaw.isFinite,
      let tilt = packet.gimbalPitch, tilt.isFinite, lens.calibrated,
      (0.04...10).contains(lens.fx), (0.04...10).contains(lens.fy),
      remaining.isFinite, price.isFinite, price >= 0, back.sane,
      box.sane, box.min() > 0, box.max() < 10,
      let sweep = BrakeSweep(
        pose: pose, telemetry: packet, profile: profile, launch: map.launch, now: now)
    else { return nil }
    nextSearch = now + 0.25
    let p = body.position
    guard map.fits(p, box), map.clear(p, back, box) else { return nil }
    let yaw = camera.yaw
    // Stay on one of the controller's quantisation axes. Body yaw can
    // change during the step, but the world axis of the reading does not.
    let heading = body.yaw - packetYaw
    let axis = Point(cos(heading), 0, sin(heading))
    if let home, completed > 0 {
      return circuit.next(
        from: p, camera: camera, axis: axis, tilt: tilt, home: home, box: box, survey: survey,
        profile: profile, sweep: sweep, spread: spread, remaining: remaining, price: price,
        excluded: excluded, previous: lastEnd)
    }
    let targets = subjects(from: camera.position, yaw: yaw, survey: survey)
    guard !targets.isEmpty else { return nil }
    let other = Point(-axis.z, 0, axis.x)
    let right = Point(cos(yaw), 0, sin(yaw))
    var best: ParallaxLeg?
    var steeper: ParallaxLeg?
    let level = map.terrain[Key(camera.position).column] ?? map.padHeight
    for unit in [axis, -axis, other, -other] where abs((unit * right).sum()) >= 0.70 {
      if opposes(unit, at: now) { continue }
      let cap = sweep.speed(along: unit, request: 0.20, in: map)
      for speed in MotionSpread.speeds {
        var corridor = spread.price(sweep, speed: speed)
        for i in 0..<3 { corridor.box[i] = max(corridor.box[i], box[i]) }
        guard corridor.box.sane, corridor.box.max() < 10 else { continue }
        let available = map.freeTravel(
          from: p, along: unit, halfExtents: corridor.box, limit: 1.6)
        if profile.simulated {
          LegEvent.probe(
            map: map, p: p, direction: unit, now: now, price: corridor,
            available: available, speed: speed)
        }
        guard cap >= speed else { continue }
        let oblique = ParallaxLeg.floorPitch(
          lens: lens, height: camera.position.y - level, half: corridor.box.x,
          relative: map.rangeError, bound: pose.positionBound(age: now - pose.time))
        let pitches = [oblique, -0.15, 0.0, -0.31]
        for n in 5...18 {
          let length = Double(n) * Key.size / 2
          if length > available { break }
          let end = p + unit * length
          guard excluded.allSatisfy({ (end - $0).length > Routes.spacing }),
            lastEnd.map({ (end - $0).length > Routes.spacing }) ?? true,
            corridor.permits(from: p, to: end, in: map)
          else { continue }
          for pitch in pitches where profile.gimbalRange.contains(pitch) {
            let front = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
            let up = right.cross(front)
            let start = camera.position
            let finish = camera.position + unit * (length - ParallaxLeg.arrival)
            var gain = 0.0
            var centre = Point.zero
            var points = [Point]()
            for (point, weight) in targets {
              let ray = point - start
              guard let need = ParallaxLeg.baseline(ray: ray, along: unit),
                (unit * (finish - start)).sum() >= need,
                Self.visible(ray, front: front, right: right, up: up, lens: lens),
                Self.visible(point - finish, front: front, right: right, up: up, lens: lens),
                Self.unobstructed(finish, point, map: map)
              else { continue }
              let key = Key(point)
              let first = seen[key] ?? survey.sightings[key]
              let finalRay = point - finish
              let wouldPair = first.map {
                ($0.direction * finalRay).sum() <= finalRay.length * cos(ParallaxLeg.angle)
              } ?? true
              let value = weight * (wouldPair ? 1 : 0.35)
              gain += value
              centre += point * value
              points.append(point)
            }
            guard gain > 0 else { continue }
            let mean = centre / gain
            guard let aim = points.min(by: { ($0 - mean).length < ($1 - mean).length }) else {
              continue
            }
            let d = aim - finish
            let turn = wrapped(atan2(d.x, -d.z) - yaw)
            let seconds = ParallaxLeg.seconds(
              length: length, speed: speed, turn: turn, tilt: 0) + abs(pitch - tilt) / 0.35
            guard FlightBudget.canSurvey(
              remaining: remaining, returnSeconds: price,
              detour: max(seconds, FlightBudget.travel(from: p, path: [end])))
            else { continue }
            let limit = ParallaxLeg.yawRate * length / speed
            let heading = yaw + min(limit, max(-limit, turn))
            let finalRight = Point(cos(heading), 0, sin(heading))
            let finalFront = Point(sin(heading) * cos(pitch), sin(pitch), -cos(heading) * cos(pitch))
            let finalUp = finalRight.cross(finalFront)
            let retained = points.filter {
              Self.visible($0 - finish, front: finalFront, right: finalRight, up: finalUp, lens: lens)
            }
            guard !retained.isEmpty else { continue }
            let support = survey.landmarks.visible(
              from: end, yaw: heading, pitch: pitch, lens: lens)
            let fraction = Double(retained.count) / Double(points.count)
            let score = gain * fraction * (0.5 + support.score) / seconds
            if let home {
              guard score > ((pitch < oblique ? steeper?.score : best?.score) ?? 0),
                let pair = RoomReturn(from: end, home: home, box: box, map: map),
                RoomReturn(from: end + unit * corridor.stop, home: home, box: box, map: map) != nil,
                FlightBudget.canSurvey(remaining: remaining, returnSeconds: max(price, pair.seconds),
                  detour: seconds) else { continue }
            }
            let leg = ParallaxLeg(
              start: p, end: end, aim: aim, pitch: pitch, speed: speed,
              score: score, samples: retained, corridor: corridor)
            if pitch < oblique {
              if score > (steeper?.score ?? 0) { steeper = leg }
            } else if score > (best?.score ?? 0) {
              best = leg
            }
          }
        }
      }
    }
    if !reported, let home, let leg = best ?? steeper {
      circuit.report(map: map, box: leg.corridor.box, start: p, home: home, lens: lens)
      reported = true
    }
    return best ?? steeper
  }
}
