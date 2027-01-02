import DroneKit
import Foundation

/// A jamb is a reason for extra caution, never evidence that the gap
/// is clear. Only the measured sweep and FlightGuard can admit motion.
struct DoorTransit {
  enum Stage { case approach, measuring, crossing, retreat, refused, complete }
  let door: Passage
  private(set) var stage = Stage.approach
  private var deadline: Double
  private var last = -Double.infinity
  private var sampleStart = 0.0
  private(set) var seconds = 0.0
  private var closest = Double.infinity
  private var advanced = 0.0
  static let allowance = 65.0
  var near: Point { door.centre - door.forward * 0.64 }
  var straight: Bool { stage == .crossing || stage == .retreat }
  var heading: Double { atan2(door.forward.x, -door.forward.z) }

  private let overlap: TrackerOverlap?
  private var sampling = false
  private var sample = 0
  /// How long it listens to the air before it goes through.
  private let patience: Double
  init(
    _ door: Passage, at now: Double, overlap: TrackerOverlap? = nil,
    patience: Double = AirSurvey.duration
  ) {
    self.patience = patience
    self.overlap = overlap
    self.door = door
    deadline = now + 16
  }

  /// Drift shaping can propose a bend or a small correction toward
  /// its anchor. Neither may replace the specific straight sweep.
  func constrain(_ wish: FlightWish) -> FlightWish {
    guard straight else { return wish }
    let axis = stage == .crossing ? door.forward : -door.forward
    guard wish.velocity.sane, wish.velocity.cross(axis).length < 1e-7,
      (wish.velocity * axis).sum() > 0
    else { return .init(phase: .hover) }
    return .init(phase: wish.phase, velocity: wish.velocity)
  }

  /// A missing picture calls for a stationary hold. All other
  /// vetoes, including newer draught and brake failures, end the
  /// attempt. Older guards only have the generic blocked reason.
  static func refused(_ reason: FlightGuardCore.Reason, requestedMove: Bool) -> Bool {
    switch reason {
    case .explorer, .stale, .recovering: return false
    case .blocked: return requestedMove
    default: return true
    }
  }

  mutating func refuse(at now: Double) {
    if stage == .crossing {
      stage = .retreat
      deadline = now + 24
      closest = .infinity
    } else {
      stage = .refused
    }
  }

  /// Require room for both the outward run and a straight backing
  /// manoeuvre. Price braking, gusts and wash even after a quiet reading.
  func provedSpeed(
    map: Volume, pose: PoseEstimate, telemetry t: Telemetry,
    profile: DroneProfile, now: Double, backing: Bool
  ) -> Double {
    guard pose.forApproach(at: now), let body = pose.body,
      let visual = pose.velocity, let fc = t.velocity, fc.sane, visual.sane,
      let brake = profile.fullStick?.braking, brake > 0, brake.isFinite,
      (0...0.5).contains(now - pose.time), (0...0.5).contains(now - t.receivedAt)
    else { return 0 }
    let axis = door.forward
    let p = body.position
    let controller = DriftControl.worldVelocity(fc, body: body)
    let momentum = max(visual.length, controller.length)
    let age = now - min(t.receivedAt, pose.time)
    let a = min(0.9, brake)
    let lag = 0.35 + age
    func stop(_ v: Double) -> Double { v * lag + v * v / (2 * a) }
    let cross = stop(max(visual.cross(axis).length, controller.cross(axis).length))
    var proof = pose
    if (visual - controller).length > 0.03 { proof.velocityError = max(0.08, proof.velocityError) }
    for speed in [0.20, 0.14, 0.10, 0.07] {
      let peak = max(speed, momentum)
      let distance = stop(peak)
      let spread = distance * sin(0.15 + 0.1 * lag)
      let radius = proof.sweepBound(age: age, speed: peak, braking: a, wind: profile.wind + 0.12)
      // Use a circumsphere here. The guard independently projects the
      // actual installation at its measured heading and tilt.
      let h = Point(repeating: profile.halfExtents.length + 0.08 + radius + cross + spread)
      guard h.sane, h.max() < 2 else { continue }
      let start = p - axis * max(distance, door.beyond(p) + 0.64)
      let end = p + axis * (backing ? distance : max(distance, 0.64 - door.beyond(p)))
      if map.clear(start, end, h), map.clear(end, start, h) { return speed }
    }
    return 0
  }

  mutating func request(
    map: Volume, pose: PoseEstimate, telemetry t: Telemetry,
    profile: DroneProfile, now: Double, measured: Bool, field: LandmarkField? = nil
  ) -> FlightWish {
    let hold = FlightWish(phase: .hover)
    guard now.isFinite, now >= last, pose.usableLock, pose.source == .camera,
      let body = pose.body, body.sane, pose.forApproach(at: now),
      (0...0.5).contains(now - pose.time), (0...0.5).contains(now - t.receivedAt)
    else { return hold }
    let previous = last
    last = now
    guard now < deadline else {
      refuse(at: now)
      return hold
    }
    let p = body.position
    let angle = wrapped(heading - body.yaw)
    let offset = p - near
    let lateral = offset - door.forward * (offset * door.forward).sum()
    if stage == .approach {
      // Translate before measuring the draught. The deadline is still
      // the original approach deadline and cannot be extended by motion.
      if let overlap, sample < 3, sampling || (offset.length <= 0.04 && abs(angle) <= 0.04) {
        guard let camera = pose.camera, camera.sane, abs(angle) <= 0.06,
          let field, let brake = profile.fullStick?.braking
        else { refuse(at: now); return hold }
        sampling = true
        let side = Point(-door.forward.z, 0, door.forward.x)
        let view = TrackedView(camera)
        let age = now - min(t.receivedAt, pose.time)
        let radius = pose.sweepBound(age: age, speed: 0.12, braking: brake, wind: profile.wind)
        let box = Point(repeating: profile.halfExtents.length + 0.08 + radius)
        while sample < 3 {
          let target = near + side * [0.12, -0.12, 0][sample]
          let d = target - p
          if d.length < 0.025 { sample += 1; continue }
          let next = TrackedView(position: camera.position + d, yaw: view.yaw, pitch: view.pitch)
          guard box.sane, map.clear(p, target, box), map.clear(target, near, box),
            overlap.keeps(view, next, field: field, lens: profile.lens, fromRoom: door)
          else { refuse(at: now); return hold }
          return .init(phase: .explore, velocity: d * min(1, 0.12 / d.length))
        }
      }
      if offset.length > 0.04 {
        let box = Point(
          repeating: profile.halfExtents.length + 0.08 + pose.positionBound(age: now - pose.time))
        guard map.clear(p, near, box), map.clear(near, p, box) else {
          refuse(at: now)
          return hold
        }
        return .init(phase: .explore, velocity: -offset * min(1.3, 0.24 / offset.length))
      }
      if abs(angle) > 0.04 {
        return .init(phase: .turn, turn: max(-0.36, min(0.36, angle)))
      }
      stage = .measuring
      sampleStart = now
      deadline = now + patience + 1
      return hold
    }
    guard abs(angle) <= 0.06, lateral.length <= 0.05 else {
      refuse(at: now)
      return hold
    }
    if stage == .measuring {
      guard offset.length <= 0.065 else {
        refuse(at: now)
        return hold
      }
      seconds += min(0.2, now - previous)
      let elapsed = now - sampleStart
      guard elapsed >= patience || (measured && elapsed >= 16) else { return hold }
      guard
        provedSpeed(map: map, pose: pose, telemetry: t, profile: profile, now: now, backing: false)
          > 0
      else {
        refuse(at: now)
        return hold
      }
      stage = .crossing
      deadline = now + 24
    }
    guard straight else { return hold }
    let backing = stage == .retreat
    let distance = 0.64 + (backing ? door.beyond(p) : -door.beyond(p))
    if distance <= 0.045 {
      stage = backing ? .refused : .complete
      return hold
    }
    if distance < closest - 0.025 {
      closest = distance
      advanced = now
    }
    let cap = provedSpeed(
      map: map, pose: pose, telemetry: t, profile: profile, now: now, backing: backing)
    guard now - advanced < 3, cap > 0 else {
      refuse(at: now)
      return hold
    }
    return .init(
      phase: .explore, velocity: door.forward * (backing ? -1.0 : 1.0) * min(distance, cap))
  }
}

/// A refusal applies to the opening as well as the precise waypoint.
/// A map update or a neighbouring lattice point cannot start a retry loop.
struct DeferredDoors {
  private var entries = [(door: Passage, until: Double)]()
  mutating func add(_ door: Passage, at now: Double) {
    entries.removeAll { $0.until <= now }
    entries.append((door, now + 90))
  }
  func blocks(from p: Point, to q: Point, at now: Double) -> Bool {
    entries.contains { item in
      let a = item.door.beyond(p)
      let b = item.door.beyond(q)
      guard item.until > now, a <= 0, b > 0 else { return false }
      let d = (p + (q - p) * (-a / (b - a)) - item.door.centre).flat
      return (d * d).sum() < 1.44
    }
  }
}
