import DroneKit
import Foundation

/// Photographic support only. No point in this cache certifies free air.
/// Keep a spatially thinned working set, independent of the paged safety map.
public struct LandmarkField: Sendable {
  public struct Support: Sendable {
    public var count = 0
    public var cells = 0
    public var range = 0.0
    public var score: Double {
      min(1, Double(count) / 24) * min(1, Double(cells) / 8)
    }
    var established: Bool { count >= 12 && cells >= 6 }
  }

  private var samples = [Point]()
  private var origins = [Point]()
  private var keys = [Key: Int]()
  private var cursor = 0
  public init() {}

  mutating func add(_ p: Point, from origin: Point? = nil) {
    guard p.sane else { return }
    let key = Key(p / 2)
    if let i = keys[key] {
      origins[i] = origin ?? p
      return
    }
    if samples.count < 512 {
      keys[key] = samples.count
      origins.append(origin ?? p)
      samples.append(p)
    } else {
      keys.removeValue(forKey: Key(samples[cursor] / 2))
      keys[key] = cursor
      origins[cursor] = origin ?? p
      samples[cursor] = p
      cursor = (cursor + 1) % samples.count
    }
  }

  public mutating func observe(_ d: DepthView, picture: CameraFrame? = nil) {
    let w = d.width
    let h = d.height
    let lens = d.lens
    guard (1...8192).contains(w), (1...8192).contains(h), d.metres.count == w * h,
      d.camera.sane, lens.calibrated, (0.04...10).contains(lens.fx), (0.04...10).contains(lens.fy),
      (0...1).contains(lens.cx), (0...1).contains(lens.cy), (0...0.25).contains(d.relativeError),
      let bound = d.positionBound, (0..<0.30).contains(bound), d.time.isFinite,
      picture != nil || (0.4...1).contains(d.texture ?? 0)
    else { return }
    for j in 0..<5 {
      for i in 0..<8 {
        let x = (2 * i + 1) * w / 16
        let y = (2 * j + 1) * h / 10
        if let picture {
          let a = picture.width
          let b = picture.height
          guard (3...8192).contains(a), (3...8192).contains(b), picture.luma.count == a * b,
            picture.lens == lens
          else { return }
          let u = min(a - 2, max(1, (2 * x + 1) * a / (2 * w)))
          let v = min(b - 2, max(1, (2 * y + 1) * b / (2 * h)))
          let k = u + v * a
          let y = picture.luma
          // Only count a spin depth sample with two-axis image contrast.
          guard abs(Int(y[k - 1]) - Int(y[k + 1])) >= 8,
            abs(Int(y[k - a]) - Int(y[k + a])) >= 8
          else { continue }
        }
        let z = Double(d.metres[y * w + x])
        guard (0.25...35).contains(z) else { continue }
        let u = ((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx
        let v = (lens.cy - (Double(y) + 0.5) / Double(h)) / lens.fy
        add(d.camera.position + d.camera.rotate(Point(u, v, -1) * z), from: d.camera.position)
      }
    }
  }

  public func visible(
    from p: SIMD3<Double>, yaw: Double, pitch: Double, lens: Lens,
    observedFrom: (SIMD3<Double>) -> Bool = { _ in true },
    include: (SIMD3<Double>) -> Bool = { _ in true }
  ) -> Support {
    var result = Support()
    guard p.sane, yaw.isFinite, pitch.isFinite, lens.calibrated else { return result }
    let right = Point(cos(yaw), 0, sin(yaw))
    let front = Point(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
    let up = right.cross(front)
    var mask: UInt64 = 0
    for (i, point) in samples.enumerated() {
      let d = point - p
      let z = (front * d).sum()
      guard (0.25...35).contains(z) else { continue }
      let u = lens.cx + lens.fx * (right * d).sum() / z
      let v = lens.cy - lens.fy * (up * d).sum() / z
      guard (0..<1).contains(u), (0..<1).contains(v) else { continue }
      // A cluster in one small image region supplies only one independent
      // bearing. Measure spread again on the coarser 4 x 3 grid.
      let x = Int(u * 8)
      let y = Int(v * 6)
      let bit = UInt64(1) << (x + 8 * y)
      guard mask & bit == 0, observedFrom(origins[i]), include(point) else { continue }
      mask |= bit
      result.cells |= 1 << (x / 2 + 4 * (y / 2))
      result.range += z
    }
    result.count = mask.nonzeroBitCount
    result.cells = result.cells.nonzeroBitCount
    result.range /= Double(max(1, result.count))
    return result
  }
}

struct Passage {
  let centre, forward: Point
  func beyond(_ p: Point) -> Double { ((p - centre) * forward).sum() }

  static func find(from p: Point, along v: Point, map: Volume, structural: Bool = false) -> Passage?
  {
    let axis = abs(v.x) > abs(v.z) ? 0 : 2
    guard p.sane, v.sane, abs(v[axis]) > 0.01 else { return nil }
    var forward = Point.zero
    forward[axis] = v[axis] > 0 ? 1 : -1
    for i in 0...6 {
      let q = p + v * (Double(i) * Key.size / abs(v[axis]))
      let side = 2 - axis
      func jamb(_ sign: Double) -> Double? {
        for j in 1...8 {
          var r = q
          r[side] += sign * Double(j) * Key.size
          let cell = Key(r)
          if map.state(cell) == .solid {
            if structural {
              // Exclude a lone depth hit and the ends of two low objects.
              r[side] += sign * Key.size
              guard map.state(Key(r)) == .solid,
                map.state(cell + Key(0, 1, 0)) == .solid,
                map.state(cell + Key(0, -1, 0)) == .solid
              else { return nil }
            }
            return cell.centre[side]
          }
        }
        return nil
      }
      if let left = jamb(-1), let right = jamb(1) {
        var centre = q
        centre[side] = (left + right) / 2
        centre[axis] = Key(q).centre[axis]
        return Passage(centre: centre, forward: forward)
      }
    }
    return nil
  }

  func needsBackView(at p: Point, landmarks: LandmarkField, lens: Lens) -> Bool {
    let yaw = atan2(forward.x, -forward.z)
    // A peek through the opening from the old side is insufficient.
    // Demand local observations, looking back or to either side.
    var local = LandmarkField.Support()
    for a in [yaw, yaw + Double.pi, yaw + Double.pi / 2, yaw - Double.pi / 2] {
      local = landmarks.visible(
        from: p, yaw: a, pitch: 0, lens: lens,
        observedFrom: { beyond($0) > 0 }, include: { beyond($0) > 0.35 })
      if local.established { return false }
    }
    return true
  }
}

struct VisualGuidance {
  struct Fix {
    let position: Point
    let yaw: Double
  }
  var bearing = BearingCommitment()
  var fix: Fix?
  var passage: Passage?
  var arcStart: Point?
  var side = 1.0

  /// Maintain parallax throughout a scan. As the bearing changes, the
  /// endpoints move around the station. Each crossing still requires a
  /// fresh swept proof, including a path back to the centre.
  mutating func crossing(at p: Point, right: Point, map: Volume, box: Point, speed: Double = 0.16)
    -> Point?
  {
    if arcStart == nil {
      arcStart = p
      side = 1
    }
    guard let origin = arcStart, (origin - p).length <= 1.1 else { return nil }
    let offset = ((p - origin) * right).sum()
    if side * offset >= 0.64 { side = -side }
    for sign in [side, -side] {
      let delta = origin + right * (0.8 * sign) - p
      guard delta.length >= 0.12 else { continue }
      let direction = delta / delta.length
      let end = p + direction * min(0.24, delta.length)
      guard map.clear(p, end, box), map.clear(end, origin, box) else { continue }
      side = sign
      return direction * min(speed, delta.length)
    }
    return nil
  }

  static func tilt(_ requested: Double?, from pitch: Double, interval: Double, lens: Lens)
    -> Double?
  {
    guard let requested, requested.isFinite, lens.fy.isFinite, lens.fy > 0 else { return nil }
    let step = min(0.04 / lens.fy, 0.35 * max(0, min(0.1, interval)))
    return pitch + max(-step, min(step, requested - pitch))
  }

  // Allow at most 4% of image width between pictures, including lateral flow.
  static func rate(lens: Lens, interval: Double, lateral: Double, depth: Double) -> Double {
    guard (0...0.5).contains(interval), lens.calibrated, (0.04...10).contains(lens.fx),
      depth.isFinite, lateral.isFinite
    else { return 0 }
    return max(0, 0.04 / (lens.fx * max(0.1, interval)) - abs(lateral) / max(0.25, depth))
  }

  func retreat(from p: Point, yaw: Double, map: Volume, box: Point) -> FlightWish? {
    guard let fix else { return nil }
    let d = fix.position - p
    guard d.length > 0.06, d.length <= 2, map.clear(p, fix.position, box) else { return nil }
    return .init(
      phase: .explore, velocity: d * min(1, 0.16 / d.length),
      turn: max(-0.1, min(0.1, wrapped(fix.yaw - yaw))))
  }

  mutating func guide(
    _ wish: FlightWish, survey: Survey, body: Pose, pose: PoseEstimate,
    lens: Lens, box: Point, interval: Double, now: Double, canDetour: Bool,
    crossingSpeed: Double = 0.16, profile: DroneProfile? = nil
  ) -> FlightWish {
    guard pose.source == .camera, pose.usableLock, let camera = pose.camera, camera.sane,
      (0...0.5).contains(now - pose.time), box.sane, box.min() > 0,
      wish.phase == .turn || wish.phase == .explore || wish.phase == .goHome
    else { return wish }
    let p = body.position
    let yaw = body.yaw
    let pitch = asin(max(-1, min(1, camera.rotate(Point(0, 0, -1)).y)))
    let field = survey.landmarks
    let here = field.visible(from: p, yaw: yaw, pitch: pitch, lens: lens)
    let supported =
      pose.forApproach(at: now)
      || (pose.confidence >= 0.75
        && profile.map { survey.volume.allowsTransit(pose, at: now, profile: $0) } == true)
    if supported, here.established {
      fix = Fix(position: p, yaw: yaw)
    } else if canDetour, !supported {
      if var back = retreat(from: p, yaw: yaw, map: survey.volume, box: box) {
        let cap = Self.rate(
          lens: lens, interval: interval, lateral: back.velocity.length, depth: here.range)
        back.turn = min(cap, max(-cap, back.turn))
        return back
      }
      // A blocked retreat is a hold. Do not pivot at a stale bearing.
      return .init(phase: .hover, gimbalPitch: pitch)
    }
    var output = wish
    let right = Point(cos(yaw), 0, sin(yaw))
    if wish.velocity.length > 0.01 {
      let step = p + wish.velocity * 0.5
      let desired = yaw + wish.turn
      let tilt = wish.gimbalPitch ?? pitch
      var best = -Double.infinity
      var candidate = desired
      for a in [desired, yaw, yaw - 0.6, yaw + 0.6, yaw + Double.pi] {
        let support = field.visible(from: step, yaw: a, pitch: tilt, lens: lens)
        let score = support.score - 0.15 * abs(wrapped(a - desired))
        if score > best {
          best = score
          candidate = a
        }
      }
      let incumbent = bearing.yaw ?? candidate
      let support = field.visible(from: step, yaw: incumbent, pitch: tilt, lens: lens)
      let score = support.score - 0.15 * abs(wrapped(incumbent - desired))
      output.turn = wrapped(bearing.choose(candidate, advantage: best - score, at: pose.time) - yaw)
      if canDetour {
        if passage == nil {
          passage = Passage.find(from: p, along: wish.velocity, map: survey.volume)
        }
        if let door = passage {
          if door.beyond(p) < -1.2 || !door.needsBackView(at: p, landmarks: field, lens: lens) {
            passage = nil
          } else {
            // Back through while retaining the old room. Once across, a
            // shallow oblique look includes the jamb and new side wall.
            let back = door.centre - door.forward * 1.5 - p
            let bearing = atan2(back.x, -back.z)
            let angle = wrapped(bearing - yaw)
            output.gimbalPitch = -0.12
            output.turn = angle
            if abs(angle) > 0.5 || door.beyond(p) > 1.5 {
              output.velocity = .zero
              output.phase = .turn
            } else {
              output.velocity *= min(1, 0.18 / wish.velocity.length)
              output.turn += door.beyond(p) > 0 ? 0.36 : 0
            }
          }
        }
      }
    } else if canDetour, abs(wish.turn) > 0.1, pitch > -1.1,
      let leg = crossing(
        at: p, right: right, map: survey.volume, box: box,
        speed: min(
          crossingSpeed,
          max(0.25, here.range)
            * Self.rate(lens: lens, interval: interval, lateral: 0, depth: here.range)))
    {
      output.phase = .explore
      output.velocity = leg
    }
    output.gimbalPitch = Self.tilt(output.gimbalPitch, from: pitch, interval: interval, lens: lens)
    let lateral = abs((right * output.velocity).sum())
    let cap = Self.rate(lens: lens, interval: interval, lateral: lateral, depth: here.range)
    let limit = output.velocity.length > 0 ? min(0.1, cap) : cap
    output.turn = max(-limit, min(limit, output.turn))
    return output
  }
}
