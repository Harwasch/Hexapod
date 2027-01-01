import DroneKit
import Foundation
import Synchronization

@testable import DroneExplore

// This file is an observer. It never returns a command or modifies a live map.
// Save the value-type guard immediately BEFORE the tick, then run copies after it.
struct GuardInputs {
  let prior: FlightGuardCore
  let map: any FreeSpace
  let now, appAt: Double
  let pose: PoseEstimate
  let telemetry: Telemetry
  var command: FlightGuardCore.OperatorCommand
  let budget: ReturnBudget
  let profile: DroneProfile
  var mapOnly, carriedProof: Bool?
  var proofSince: Double?
  var twiceSeen: Int?
  var groundCheck: String?
  var visiblePad: [SIMD2<Double>]?
  var lastClearSquare: SIMD3<Double>?
  var minimumHeight, lastClearAge: Double?
  var homeLegs: Int?
  var routeStamp: Double?
  var viewTime: Double?
  #if SORTIE_ROUTE || SORTIE_GROUND
    var homeRoute: FlightGuardCore.HomeRoute?

    var landingView: LandingView? = nil
    var hasView: Bool { landingView != nil }
  #else
    var hasView: Bool { false }
  #endif

  func replay(_ wish: FlightWish, recording: (any FreeSpace)? = nil) -> FlightGuardCore.Decision {
    var copy = prior
    return apply(&copy, wish, recording: recording)
  }

  // Exactly one call site for the live step and every read-only replay.
  func apply(_ core: inout FlightGuardCore, _ wish: FlightWish, recording: (any FreeSpace)? = nil)
    -> FlightGuardCore.Decision
  {
    #if SORTIE_ROUTE || SORTIE_GROUND
      return core.step(
        now: now, wish: wish, pose: pose, telemetry: telemetry, pictureAt: pose.time,
        space: recording ?? map, appAt: appAt, command: command, returnBudget: budget,
        landingView: landingView, homeRoute: homeRoute)
    #else
      return core.step(
        now: now, wish: wish, pose: pose, telemetry: telemetry, pictureAt: pose.time,
        space: recording ?? map, appAt: appAt, command: command, returnBudget: budget)
    #endif
  }
}

struct Sweep: Encodable {
  let unit, half: P
  let limit, proved: Double
}

final class Recorder: FreeSpace {
  struct Calls: Sendable {
    var tracked = false
    var shaft: LandingShaft?
    var limit: Double?
    var sweeps = [Sweep]()
    var vertical: (P, Sweep)?

    func zeroHover(at p: P) -> Sweep? {
      guard let (origin, probe) = vertical, origin == p, probe.proved == 0 else { return nil }
      return probe
    }
  }
  let calls = Mutex(Calls())
  let base: any FreeSpace
  init(_ base: any FreeSpace) { self.base = base }
  var ceiling: Double? { base.ceiling }
  func speedLimit(at p: P, along v: P) -> Double {
    let n = base.speedLimit(at: p, along: v)
    calls.withLock { $0.limit = n }
    return n
  }
  func freeTravel(from p: P, along v: P, halfExtents h: P, limit d: Double) -> Double {
    let result = base.freeTravel(from: p, along: v, halfExtents: h, limit: d)
    let probe = Sweep(unit: v, half: h, limit: d, proved: result)
    calls.withLock {
      $0.sweeps.append(probe)
      if v == P(0, 1, 0), d == 0.001 { $0.vertical = (p, probe) }
    }
    return result
  }
  func landingShaft(at p: P, halfExtents h: P) -> LandingShaft {
    let result = base.landingShaft(at: p, halfExtents: h)
    calls.withLock {
      $0.tracked = true
      if $0.shaft == nil { $0.shaft = result }
    }
    return result
  }
  func nearestLandingSpot(from p: P, halfExtents h: P) -> P? {
    base.nearestLandingSpot(from: p, halfExtents: h)
  }
  func ground(at p: SIMD2<Double>) -> GroundEstimate? { base.ground(at: p) }
}

// Count open 16 cm voxels, not rays through empty-looking pixels. Compare the
// SAME world cells with the map captured immediately after phone initialization.
struct Air: Encodable {
  var cells = [Int](repeating: 0, count: 4)
  var open = [Int](repeating: 0, count: 4)
  var spin = [Int](repeating: 0, count: 4)
  var retained = [Int](repeating: 0, count: 4)
  init(_ body: Pose, _ current: Volume, _ initial: Volume) {
    let origin = Key(body.position)
    let front = body.worldRate(P(0, 0, -1))
    let right = body.worldRate(P(1, 0, 0))
    for i: Int32 in -10...10 {
      for k: Int32 in -10...10 {
        let column = origin + Key(i, 0, k)
        let v = (column.centre - body.position) * P(1, 0, 1)
        if v.norm > 1.5 { continue }
        let x = (v * right).sum()
        let z = (v * front).sum()
        let sector = abs(z) >= abs(x) ? (z >= 0 ? 0 : 2) : (x >= 0 ? 1 : 3)
        for j: Int32 in -4...4 {
          let key = column + Key(0, j, 0)
          if abs(key.centre.y - body.position.y) > 0.5 { continue }
          let old = initial.open(key, lifting: false)
          let live = current.open(key, lifting: false)
          cells[sector] += 1
          if old { spin[sector] += 1 }
          if live { open[sector] += 1 }
          if live && old { retained[sector] += 1 }
        }
      }
    }
  }
}

struct DepthAudit: Encodable {
  let time: Double
  let samples: Int
  let originalBound, bound: Double?
  let integrated: Bool
  init(_ depth: DepthView, submitted: DepthView?, map: any FreeSpace) {
    time = depth.time
    samples = depth.metres.lazy.filter { $0.isFinite && $0 > 0 }.count
    originalBound = depth.positionBound
    bound = submitted?.positionBound
    integrated = (map as? Volume)?.observation == depth.time
  }
}

extension Pose {
  // FlightGuard normalizes the quaternion when converting FC body velocity.
  func worldRate(_ v: P) -> P {
    let axis = P(rotation.x, rotation.y, rotation.z)
    return v + (2 / (rotation * rotation).sum()) * axis.cross(rotation.w * v + axis.cross(v))
  }
  var headingInMap: Double {
    let nose = worldRate(P(0, 0, -1))
    return atan2(nose.x, -nose.z)
  }
}

struct OptionsAudit: Encodable {
  static let distances = [0.1, 0.25, 0.5]
  static let neighbours: [P] = {
    var rays = [P]()
    for x in -1...1 {
      for y in -1...1 {
        for z in -1...1 {
          let d = P(Double(x), Double(y), Double(z))
          if d.norm > 0 { rays.append(d / d.norm) }
        }
      }
    }
    return rays
  }()
  let rays: [P]
  // Indices into rays. FlightGuard permits a velocity, never a position jump.
  var starts = [[Int]](), full = [[Int]](), spatial = [[Int]]()
  var stationaryHalf: P?
  var hover = false
  var conflicts = false
  init(_ input: GuardInputs, rates: [P], request: P, brake: Double, age: Double) {
    let moving = rates.filter { $0.norm > 0.03 }.map { $0 / $0.norm }
    let axis = moving.reduce(P.zero, +)
    conflicts = moving.count == 2 && (moving[0] * moving[1]).sum() < cos(0.2)
    var directions = Self.neighbours
    for v in moving + [axis, request] where v.norm > 0 {
      let d = v / v.norm
      if !directions.contains(d) { directions.append(d) }
    }
    rays = directions
    hover = input.replay(.init(phase: .hover)).reason == .explorer
    if let body = input.pose.body, (0...0.5).contains(age) {
      let h = input.profile.halfExtents
      let r = hypot(h.x, h.z)
      let up = body.worldRate(P(0, 1, 0))
      let tilt = hypot(up.x, up.z)
      let radius = input.pose.sweepBound(
        age: age, speed: 0, braking: brake, wind: input.profile.wind)
      if radius.isFinite {
        stationaryHalf = P(r + h.y * tilt, h.y + r * tilt, r + h.y * tilt) + (0.08 + radius)
      }
    }
    let a = brake * (0.35 + age)
    for distance in Self.distances {
      let speed = sqrt(a * a + 2 * brake * distance) - a
      var approved = [Int]()
      var reached = [Int]()
      var clear = [Int]()
      for (index, d) in directions.enumerated() {
        // Independent map-only question, including on directions that the
        // measured motion vetoes. No projection, no replacement air evidence.
        if let half = stationaryHalf, let p = input.pose.body?.position,
          input.map.freeTravel(from: p, along: d, halfExtents: half, limit: distance) == distance
        {
          clear.append(index)
        }
        // The guard's measured-motion clause vetoes every speed on this
        // ray. Skip only definite mismatches, never the rounding boundary.
        if !FlightGuardCore.requiredProof.contains("transition"),
          moving.contains(where: { ($0 * d).sum() < cos(0.1) - 1e-12 })
        {
          continue
        }
        let result = input.replay(.init(phase: .explore, velocity: d * speed))
        guard result.reason == .explorer, !result.landing, let stick = input.profile.fullStick
        else { continue }
        let s = result.sticks
        let actual = P(s.right * stick.right, s.up * stick.up, -s.forward * stick.forward).norm
        if actual > 0 {
          approved.append(index)
          // Only compensate for the 128-ulp normalization in boundedVelocity.
          if actual >= speed * (1 - 256 * Double.ulpOfOne) { reached.append(index) }
        }
      }
      spatial.append(clear)
      starts.append(approved)
      full.append(reached)
    }
  }
}

struct Refusal: Encodable {
  let request: String
  let pitch: Double?
  let position, visual, controller: P?
  let measured: Telemetry
  let age: Double
  var angle = [Double?]()
  var launchRequested: Bool
  var conditions = [String]()
  var shaftAge: Double?
  var sweeps = [Sweep]()
  var options: OptionsAudit?
  var yawError, altitudeError, padDistance: Double?
  var queriedSpeedLimit: Double?
  var provedRequest: Double?
  // Only the direction logger needs the decisive sweep. Retain the
  // original numbers before discarding the brake suffix of the query log.
  var limitingProbe: Sweep?
  var rejectedStop: Double?
  var owner = "guard"
  var cause: String { conditions.first ?? "other" }

  // No map call is different from a measured zero. Re-run the guard
  // with a stationary wish so a translation sweep cannot stand in for hover.
  static func failedHover(_ input: GuardInputs, at p: P) -> Sweep? {
    guard input.telemetry.flight == .flying, input.command == .none else { return nil }
    let recorder = Recorder(input.map)
    let wish = FlightWish(phase: .hover)
    let hold = input.replay(wish, recording: recorder)
    guard hold.reason == .blocked, !hold.landing, hold == input.replay(wish) else { return nil }
    return recorder.calls.withLock { $0.zeroHover(at: p) }
  }

  static func request(_ wish: FlightWish, _ t: Telemetry) -> String {
    var axes = [String]()
    if wish.phase == .land || wish.phase == .done { return "land" }
    if wish.velocity.norm > 0 { axes.append("move") }
    if wish.turn != 0 { axes.append("turn") }
    if let target = wish.gimbalPitch, abs(target - (t.gimbalPitch ?? 0)) > 1e-6 {
      axes.append("tilt")
    }
    return axes.isEmpty ? "hover" : axes.joined(separator: "+")
  }

  init(
    _ input: GuardInputs, _ wish: FlightWish, _ decision: FlightGuardCore.Decision, offset: Double?,
    heights: (Double, Double)?, alternatives: Bool = true
  ) throws {
    let t = input.telemetry
    let pose = input.pose
    request = Self.request(wish, t)
    pitch = wish.gimbalPitch
    launchRequested = input.command == .takeOff
    measured = t
    age = input.now - min(t.receivedAt, pose.time)
    position = pose.body?.position
    visual = pose.velocity
    controller = t.velocity.flatMap { pose.body?.worldRate($0) }
    guard let body = pose.body, let brake = input.profile.fullStick?.braking else {
      conditions = ["missing pose"]
      return
    }
    let tap = Recorder(input.map)
    // Recorder forwards every spatial query verbatim. Fail closed if the
    // observation itself ever changes a decision (e.g. a different map type).
    if pose.source == .camera {
      guard input.replay(wish, recording: tap) == decision else {
        throw DroneFailure.refused("Guard replay diverged")
      }
    }
    let calls = tap.calls.withLock { $0 }
    if case .clear(let y, let seen) = calls.shaft, seen.isFinite, seen >= 0,
      y.isFinite, y <= body.position.y, y >= body.position.y - 100
    {
      shaftAge = input.now - seen
    }
    sweeps = calls.sweeps
    queriedSpeedLimit = calls.limit
    if let heights, let altitude = t.height {
      altitudeError = abs(body.position.y - (heights.0 + altitude - heights.1))
    }
    if launchRequested, let volume = input.map as? Volume {
      padDistance = (body.position - volume.launch).norm
    }
    if let offset, let yaw = t.attitude?.y {
      let delta = body.headingInMap - yaw - offset
      yawError = abs(atan2(sin(delta), cos(delta)))
    }
    let rates = [visual, controller].compactMap { $0 }
    if alternatives && t.flight == .flying && input.command == .none {
      options = OptionsAudit(input, rates: rates, request: wish.velocity, brake: brake, age: age)
    }
    if decision.landing {
      conditions = ["landing latched"]
      return
    }
    if decision.reason == .stale || decision.reason == .silent {
      owner = "timing"
      if age > 0.5 || age < 0 || input.now - input.appAt > 0.25 {
        conditions = ["stale by time"]
      } else if t.velocity == nil || t.attitude == nil || t.height == nil || t.batteryPercent == nil
      {
        conditions = ["missing telemetry"]
      } else if (yawError ?? 0) > 0.15 {
        conditions = ["heading mismatch"]
        owner = "request"
      } else if calls.tracked {
        conditions = ["waiting after loss"]
      } else {
        conditions = ["other stale"]
        owner = "guard"
      }
      return
    }
    guard decision.reason == .blocked, pose.source == .camera else {
      conditions = [String(describing: decision.reason)]
      return
    }
    let turn = abs(wish.turn) > 0.1 && wish.phase != .hover
    let moving =
      !turn && (wish.phase == .explore || wish.phase == .goHome) && wish.velocity.norm > 0
    let unit = moving ? wish.velocity / wish.velocity.norm : P(0, 1, 0)
    // Separate measured braking calls from the initial request and any
    // binary search. The guard calls these in visual then FC order.
    // The transition proof may append a final map probe after both stops.
    let transition =
      FlightGuardCore.requiredProof.contains("transition")
      && sweeps.last.map {
        $0.limit == 0.001 && $0.unit == P(-1, 0, 0) && $0.half.min() > 1.5
      } == true
    var end = sweeps.count - (transition ? 1 : 0)
    var brakes = [String]()
    var failedBrakes = [String: Sweep]()
    for (index, v) in [visual, controller].enumerated().reversed() {
      guard let v, v.norm > 0 else { continue }
      let stop = (0.35 + age) * v.norm + v.norm * v.norm / (2 * brake)
      if end > 0, abs(sweeps[end - 1].limit - stop) < 1e-10,
        (sweeps[end - 1].unit - v / v.norm).norm < 1e-10
      {
        end -= 1
        if sweeps[end].proved < sweeps[end].limit {
          let sensor = index == 0 ? "visual brake" : "FC brake"
          failedBrakes[sensor] = sweeps[end]
          brakes.append(sensor)
        }
      } else {
        brakes.append("brake outside envelope")
        if !alternatives { rejectedStop = stop }
      }
    }
    let probes = sweeps.prefix(end)
    if !alternatives {
      provedRequest = probes.filter { $0.limit == $0.proved }.map(\.limit).max() ?? 0
    }
    if let altitudeError, altitudeError > 0.1 + min(0.1, 2 * pose.error) {
      conditions.append("height mismatch")
    }
    #if SORTIE_ROUTE || SORTIE_GROUND
      if let yawError, yawError > 0.15 { conditions.append("heading mismatch") }
    #endif
    if let padDistance, padDistance >= 0.05 { conditions.append("pad mismatch") }
    if input.map.ceiling?.isFinite != true { conditions.append("missing ceiling") }
    if let limit = calls.limit, limit <= 0 { conditions.append("speed limit") }
    if !probes.contains(where: { $0.proved == $0.limit }) {
      if let test = probes.min(by: { $0.limit < $1.limit }) {
        let h = input.profile.halfExtents
        let r = hypot(h.x, h.z)
        let up = body.worldRate(P(0, 1, 0))
        let tilt = hypot(up.x, up.z)
        let nominal = P(r + h.y * tilt, h.y + r * tilt, r + h.y * tilt) + 0.08
        let free = input.map.freeTravel(
          from: body.position, along: test.unit, halfExtents: nominal, limit: test.limit)
        conditions.append(free == test.limit ? "clearance against error" : "no proved air")
      } else {
        conditions.append("outside envelope")
      }
    }
    if transition { conditions.append("transition map") }
    for (index, v) in [visual, controller].enumerated() {
      guard let v, v.norm > 0 else {
        angle.append(nil)
        continue
      }
      let dot = (v * unit).sum()
      angle.append(acos(max(-1, min(1, dot / v.norm))))
      if v.norm > 0.03 && (turn || (moving && dot < v.norm * cos(0.1))) {
        conditions.append(index == 0 ? "visual direction" : "FC direction")
      }
    }
    // In the transition guard a failed braking proof returns before
    // attempting a change of direction. Preserve the old audit order otherwise.
    if FlightGuardCore.requiredProof.contains("transition") {
      conditions.insert(
        contentsOf: brakes.reversed(),
        at: conditions.firstIndex { $0.hasSuffix("direction") } ?? conditions.count)
    } else {
      conditions.append(contentsOf: brakes.reversed())
    }
    if conditions.isEmpty { conditions = ["other blocked"] }
    if [
      "brake outside envelope", "visual brake", "FC brake", "no proved air",
      "clearance against error", "outside envelope",
    ].contains(cause),
      let hover = Self.failedHover(input, at: body.position)
    {
      conditions.removeAll { $0 == "brake outside envelope" }
      conditions.insert(HoverClosure.label, at: 0)
      limitingProbe = hover
      owner = "map"
      return
    }
    if !alternatives {
      switch cause {
      case "clearance against error", "no proved air":
        limitingProbe = probes.min(by: { $0.limit < $1.limit })
      case "transition map":
        limitingProbe = sweeps.last
      default:
        limitingProbe = failedBrakes[cause]
      }
    }
    if options?.starts.contains(where: { !$0.isEmpty }) == true {
      owner = "request"
    } else if cause.contains("direction") {
      owner = "guard"
    } else if cause.contains("brake") || cause.contains("air") || cause.contains("clearance") {
      owner = "map"
    }
  }
}

final class Audit {
  private var spin: Volume?
  private var offset: Double?
  private var heights: (Double, Double)?
  func begin(_ space: any FreeSpace) { spin = space as? Volume }
  func air(_ pose: PoseEstimate, _ map: any FreeSpace) -> Air? {
    guard let spin, let volume = map as? Volume, let body = pose.body, pose.usableLock else {
      return nil
    }
    return Air(body, volume, spin)
  }
  func inspect(
    _ input: GuardInputs, wish: FlightWish, decision: FlightGuardCore.Decision, delivered: Bool,
    alternatives: Bool = true
  ) throws -> Refusal? {
    if decision.action == .takeOff, let body = input.pose.body,
      let yaw = input.telemetry.attitude?.y
    {
      offset = body.headingInMap - yaw
      if let h = input.telemetry.height { heights = (body.position.y, h) }
    }
    guard delivered, input.pose.usableLock else { return nil }
    switch decision.reason {
    case .grounded, .takingOff, .explorer, .landed: return nil
    default:
      return try Refusal(
        input, wish, decision, offset: offset, heights: heights, alternatives: alternatives)
    }
  }
}
