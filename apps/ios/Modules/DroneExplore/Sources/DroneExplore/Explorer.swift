import DroneKit
import Foundation

private struct Checkpoint: Codable {
  let version: Int
  let launch: Pose
  let space: ScanSpace
  let sightings: [Key: Sight]
  let visited: [Point]
}

private struct Closed: FreeSpace {
  func freeTravel(from: Point, along: Point, halfExtents: Point, limit: Double) -> Double { 0 }
}

/// A new station commits the battery to a round trip over the checked
/// detour, including turns and five gimbal sweeps. The reserve is separate.
struct FlightBudget {
  static func travel(from start: Point, path: [Point]) -> Double {
    var last = start
    var seconds = 0.0
    for node in path {
      seconds += (node - last).length / 0.22 + 2
      last = node
    }
    return seconds
  }

  static func canSurvey(remaining: Double, returnSeconds: Double, detour: Double) -> Bool {
    remaining >= returnSeconds + 50 + 2 * detour
  }
}

public actor DroneExplorer: DroneExploring {
  private var survey: Survey?
  private var profile: DroneProfile?
  private var launch: Pose?
  private var home = Point.zero
  private var path: [Point] = []
  private var visited: [Point] = []
  private var target: Viewpoint?
  private var pitches: [Double] = []
  private var sweep = 0.0
  private var previousYaw: Double?
  private var aligned = false
  private var returning = false, landing = false
  private var rescanUntil = 0.0
  private var retracing = false
  private var started: Double?
  private var lastTime = -Double.infinity
  private var lastTelemetry = -Double.infinity
  private var lastPose: PoseEstimate?
  private var rejectedAt: Double?
  private var budget: Double?
  private var sinceProgress = 0.0, closest = Double.infinity
  public private(set) var returnSeconds = 0.0

  public init() {}

  public func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) throws {
    survey = nil
    guard space.valid, scan.launch.sane, space.allows(scan.launch.position.flat, margin: 0.25),
      abs(scan.launch.position.y - space.floor) <= 0.3, profile.halfExtents.sane,
      profile.halfExtents.min() > 0, profile.halfExtents.max() <= 1,
      profile.flightSeconds.isFinite, profile.flightSeconds > 0,
      profile.gimbalRange.lowerBound.isFinite, profile.gimbalRange.upperBound.isFinite,
      scan.keyframes.count <= 512
    else { throw DroneFailure.refused("Scan limits") }
    var fresh = Survey(volume: Volume(space: space, launch: scan.launch.position))
    for f in scan.keyframes { fresh.observe(f.depth, spin: true) }
    try fresh.volume.mesh(scan)
    guard !fresh.volume.exhausted else { throw DroneFailure.refused("Volume limit") }
    visited = []
    if let resume {
      guard resume.count <= 24_000_000 else { throw DroneFailure.refused("Resume size") }
      let data = try JSONDecoder().decode(Checkpoint.self, from: resume)
      guard data.version == 1, data.space == space, data.launch == scan.launch,
        data.visited.count <= 1024, data.visited.allSatisfy({ $0.sane }),
        data.sightings.count <= 150_000,
        data.sightings.values.allSatisfy({ abs($0.direction.length - 1) < 1e-5 })
      else { throw DroneFailure.refused("Resume mismatch") }
      // Never restore old clearance. Rebuild from this battery's observations.
      fresh.sightings = data.sightings
      fresh.covered = fresh.sightings.values.filter(\.covered).count
      visited = data.visited
    }
    survey = fresh
    self.profile = profile
    launch = scan.launch
    home = scan.launch.position + Point(0, 1.2, 0)
    lastTime = -.infinity
    lastTelemetry = -.infinity
    lastPose = nil
    rejectedAt = nil
    budget = nil
    returnSeconds = 0
    returning = false
    landing = false
    rescanUntil = 0
    retracing = false
    started = nil
    path = []
    target = nil
    pitches = []
    previousYaw = nil
    sweep = 0
    aligned = false
    closest = .infinity
  }

  public func saved() throws -> Data {
    guard let launch, let survey else { throw DroneFailure.refused("No scan") }
    return try JSONEncoder().encode(
      Checkpoint(
        version: 1, launch: launch, space: survey.volume.space,
        sightings: survey.sightings, visited: visited))
  }

  public func freeSpace() -> any FreeSpace {
    guard let survey else { return Closed() }
    return survey.volume
  }

  public func progress() -> ScanProgress {
    .init(coverage: survey?.coverage ?? 0, secondsLeft: budget, path: path)
  }

  public func observe(_ depth: DepthView) {
    if lastTime.isFinite {
      guard depth.time >= lastTime - 0.55, depth.time <= lastTime + 0.5 else { return }
    }
    if let previous = lastPose, let camera = previous.camera ?? previous.body {
      let age = abs(depth.time - previous.time)
      guard age < 0.75, (depth.camera.position - camera.position).length <= 0.25 + 2 * age,
        rejectedAt == nil
      else { return }
    }
    survey?.observe(depth)
  }

  private func headHome() {
    if !returning {
      returning = true
      target = nil
      path = []
      pitches = []
      closest = .infinity
    }
  }

  private func land() -> FlightWish {
    landing = true
    path = []
    return .init(phase: .land)
  }

  public func wish(pose: PoseEstimate, telemetry t: Telemetry, now: Double) -> FlightWish {
    let hover = FlightWish(phase: .hover)
    if landing {
      return t.flight == .grounded && t.motorsOn == false ? .init(phase: .done) : land()
    }
    guard let profile, survey != nil, now.isFinite, now >= 0, now >= lastTime else { return hover }
    lastTime = now
    guard t.receivedAt >= lastTelemetry, (0...0.5).contains(now - t.receivedAt) else {
      return hover
    }
    lastTelemetry = t.receivedAt
    if t.flight == .landing || t.batteryCritical || t.landingReason != nil { return land() }
    guard t.flight == .flying, t.motorsOn == true else { return hover }
    survey?.volume.ground = false
    guard let survey, let percent = t.batteryPercent, (0...100).contains(percent),
      (0...0.5).contains(now - pose.time), pose.state == .locked,
      (0.5...1).contains(pose.confidence),
      (0...0.12).contains(pose.error), let body = pose.body, body.sane,
      pose.velocity?.sane != false
    else { return hover }
    let p = body.position
    if let old = lastPose, let b = old.body {
      let dt = pose.time - old.time
      guard dt >= 0 else { return hover }
      // A persistent jump cannot become credible just by waiting. Bound
      // the time horizon and hold until relocalised, then request landing.
      guard dt > 0 || old == pose,
        (b.position - p).length <= 2 * min(0.5, dt) + old.error + pose.error + 0.05
      else {
        let first = rejectedAt ?? now
        rejectedAt = first
        return now - first >= 2 ? land() : hover
      }
    }
    rejectedAt = nil
    lastPose = pose
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let box = Point(radius, profile.halfExtents.y, radius) + Point(repeating: 0.13 + 2 * pose.error)
    let map = survey.volume
    if started == nil {
      started = now
      sinceProgress = now
      target = .init(position: p, yaw: body.yaw, pitch: 0, score: 0)
    }
    let reserve = max(15, 0.2 * profile.flightSeconds)
    let remaining = profile.flightSeconds * percent / 100 - reserve
    budget = max(0, remaining)
    returnSeconds = max(returnSeconds, (p - home).length / 0.22 + 12)
    if remaining <= returnSeconds + 15 { headHome() }
    if now - sinceProgress > 10 {
      if returning && map.canLand(p, box) { return land() }
      headHome()
      sinceProgress = now
    }

    if !returning, let view = target, path.isEmpty {
      if pitches.isEmpty {
        let limits = profile.gimbalRange
        let choices = [0.0, -0.75, -1.35, 0.78, 1.05]
        pitches = choices.sorted { abs($0 - view.pitch) < abs($1 - view.pitch) }
          .map { max(limits.lowerBound, min(limits.upperBound, $0)) }
        previousYaw = nil
        aligned = view.score == 0
      }
      if !aligned {
        let delta = wrapped(view.yaw - body.yaw)
        if abs(delta) > 0.2 {
          return .init(phase: .turn, turn: max(-1, min(1, delta * 2)), gimbalPitch: pitches[0])
        }
        aligned = true
      }
      if let previousYaw {
        let delta = wrapped(body.yaw - previousYaw)
        if abs(delta) < 0.6 {
          sweep += delta
          if delta > 0.005 { sinceProgress = now }
        }
      }
      previousYaw = body.yaw
      if sweep >= 2 * Double.pi {
        pitches.removeFirst()
        sweep = 0
      }
      if let tilt = pitches.first {
        return .init(phase: visited.isEmpty ? .turn : .explore, turn: 1, gimbalPitch: tilt)
      }
      visited.append(p)
      target = nil
      if visited.count >= 5 && survey.coverage >= 0.94 { headHome() }
    }

    if now < rescanUntil {
      let tilt = (p - home).length < 0.20 || !map.fits(p, box) ? -1.45 : -0.12
      return .init(phase: .turn, turn: 0.9, gimbalPitch: tilt)
    }
    if path.isEmpty || !map.clear(p, path[0], box) {
      let routes = Routes(map: map, box: box, from: p, home: home)
      var back = routes.path(to: home)
      if back.isEmpty {
        // A newly occupied threshold can split the map. Move only as far as
        // verified clearance permits, then rescan from the nearer shore.
        if !returning {
          retracing = true
          target = nil
          path = []
        }
        let nearest = routes.nodes.map { routes.point($0) }.min {
          ($0 - home).length < ($1 - home).length
        }
        if let nearest, (nearest - home).length < (p - home).length - 0.25 {
          back = routes.path(to: nearest)
        }
        if back.isEmpty && now - sinceProgress > 7 {
          headHome()
          let pads = routes.nodes.map { routes.point($0) }.filter { map.canLand($0, box) }
          if let pad = pads.min(by: { ($0 - home).length < ($1 - home).length }) {
            back = routes.path(to: pad)
          }
        }
        if back.isEmpty {
          path = []
          rescanUntil = now + 0.5
          return .init(phase: .turn, turn: 0.9, gimbalPitch: -0.12)
        }
      } else {
        retracing = false
      }
      returnSeconds = FlightBudget.travel(from: p, path: back) + 12
      if remaining < returnSeconds + 50 { headHome() }
      if !returning && !retracing {
        if let next = routes.best(survey: survey, visited: visited) {
          target = next
          path = routes.path(to: next.position)
        }
        if path.isEmpty
          || !FlightBudget.canSurvey(
            remaining: remaining, returnSeconds: returnSeconds,
            detour: FlightBudget.travel(from: p, path: path))
        {
          headHome()
        }
      }
      if returning || retracing { path = back }
      closest = .infinity
    }
    guard let node = path.first else { return hover }
    let delta = node - p
    let distance = delta.length
    if distance < closest - 0.04 {
      closest = distance
      sinceProgress = now
    }
    if distance < (returning && path.count == 1 ? 0.06 : 0.105) {
      path.removeFirst()
      closest = .infinity
      if returning && path.isEmpty {
        if (p - home).length < 0.06 && map.canLand(p, box) { return land() }
        rescanUntil = now + 0.5
        return .init(phase: .turn, turn: 0.9, gimbalPitch: -1.2)
      }
      return hover
    }
    let heading = atan2(delta.x, -delta.z)
    let velocity = delta * min(0.42 / distance, 1.45)
    return .init(
      phase: returning ? .goHome : .explore, velocity: velocity,
      turn: max(-1, min(1, wrapped(heading - body.yaw) * 2)), gimbalPitch: -0.12)
  }
}
