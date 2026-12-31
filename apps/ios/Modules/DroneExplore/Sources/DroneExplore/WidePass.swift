import DroneKit
import Foundation

/// Order long strips before infill. Plan geometry suggests an aim only.
/// Each stick request still needs a live, swept clearance proof.
struct WidePass {
  let home: Point
  var lanes: [Flat] = []
  var breadcrumb: [Point]
  var returning = false
  var done = false
  var closest = Double.infinity
  var advanced = 0.0
  var elapsed = 0.0
  var start = 0.0
  var previous = Point.zero
  var length = 0.0
  var turnUntil = 0.0
  var remembered = -Double.infinity
  var countdown = 12.0
  var desiredHeight: Double
  var phase: FlightWish.Phase = .hover

  init(mission: Mission, home: Point, ceiling: Double) {
    self.home = home
    breadcrumb = [home]
    desiredHeight = min(ceiling - 2.8, home.y + 8.5)
    let pitch = max(4, min(15, 1.65 * desiredHeight))
    let sorted = mission.scan.sorted {
      (mission.order.firstIndex(of: $0.id) ?? Int.max)
        < (mission.order.firstIndex(of: $1.id) ?? Int.max)
    }
    for area in sorted {
      let xs = area.outline.map(\.x)
      let zs = area.outline.map(\.y)
      let long = xs.max()! - xs.min()! >= zs.max()! - zs.min()!
      let a = long ? xs : zs
      let b = long ? zs : xs
      let inset = min(8, (a.max()! - a.min()!) * 0.09)
      let left = a.min()! + inset
      let right = a.max()! - inset
      let centre = (b.max()! + b.min()!) / 2
      let count = min(64, max(1, Int(ceil((b.max()! - b.min()!) / pitch))))
      let spacing = (b.max()! - b.min()!) / Double(count)
      func point(_ x: Double, _ z: Double) -> Flat { long ? Flat(x, z) : Flat(z, x) }
      // Cross the middle first, then fan out on both sides and bisect
      // the widest gaps on subsequent passes.
      let half = count / 2
      var rows = [centre]
      for sign in [-1.0, 1.0] {
        if half > 0 { for k in 1...half { rows.append(centre + sign * Double(k) * spacing) } }
      }
      var edge = left
      for row in rows where row > b.min()! + 1 && row < b.max()! - 1 {
        if let last = lanes.last {
          let z = long ? last.y : last.x
          if abs(z - row) > spacing * 2 {
            lanes.append(point(0, z))
            lanes.append(point(0, row))
          } else {
            lanes.append(point(edge, row))
          }
        } else {
          lanes.append(point(edge, row))
        }
        edge = edge == left ? right : left
        lanes.append(point(edge, row))
      }
    }
  }

  mutating func wish(
    map: Volume, profile: DroneProfile, body: Pose, pose: PoseEstimate, remaining: Double,
    now: Double
  ) -> FlightWish {
    let p = body.position
    let age = now - pose.time
    let hover = FlightWish(phase: .hover, gimbalPitch: -0.1)
    guard let brake = profile.fullStick?.braking, brake > 0 else { return hover }
    let nominal =
      Point(
        hypot(profile.halfExtents.x, profile.halfExtents.z), profile.halfExtents.y,
        hypot(profile.halfExtents.x, profile.halfExtents.z)) + 0.08
    if start == 0 {
      start = now
      advanced = now
      previous = p
    }
    if pose.source == .camera { remembered = pose.time }
    if (previous - p).length > 0.8 {
      length += (previous - p).length
      previous = p
    }
    let deltaHome = p - home
    if !returning && (p - breadcrumb.last!).length > 3 { breadcrumb.append(p) }
    if returning {
      while breadcrumb.count > 1 && (p - breadcrumb.last!).length < 0.8 { breadcrumb.removeLast() }
    }
    let distance = zip(breadcrumb, breadcrumb.dropFirst()).reduce((p - breadcrumb.last!).length) {
      $0 + ($1.0 - $1.1).length
    }
    let pace = min(1.2, max(0.25, length / max(1, now - start)))
    countdown = distance / pace + 12 + abs(deltaHome.y) / 0.4 + Double(breadcrumb.count) * 0.5
    if !returning && (remaining < countdown + 32 || lanes.isEmpty || now - advanced > 9) {
      returning = true
      advanced = now
      closest = .infinity
    }
    if returning && deltaHome.length < 0.12 {
      if pose.source == .camera,
        case .clear = map.landingShaft(at: p, halfExtents: nominal + pose.positionBound(age: age))
      {
        done = true
        return .init(phase: .land)
      }
      return .init(phase: .hover, gimbalPitch: profile.gimbalRange.lowerBound)
    }

    // Take the longest independently clear shortcut to a recorded
    // breadcrumb. A blocked corner never grants a straight-line return.
    let lowRadius = pose.sweepBound(age: age, speed: 0.1, braking: brake, wind: profile.wind)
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
      if run < 0.65 {
        lanes.removeFirst()
        closest = .infinity
        advanced = now
        turnUntil = now + 0.5
        return hover
      }
      goal = Point(lane.x, p.y + min(max(0, desiredHeight - p.y), run * 0.16), lane.y)
    }
    let delta = goal - p
    let range = delta.length
    guard range > 0.01 else { return hover }
    if range < closest - 0.12 {
      closest = range
      advanced = now
    }
    let angle = hypot(delta.x, delta.z) > 1.0 ? atan2(delta.x, -delta.z) : body.yaw
    let turn = wrapped(angle - body.yaw)
    if abs(turn) > 0.12 || now < turnUntil {
      return .init(phase: .turn, turn: max(-0.85, min(0.85, turn * 1.5)), gimbalPitch: -0.08)
    }
    var direction = delta / range
    func limit(_ v: Point) -> Double {
      var best = 0.0
      // The same stop and age model as the guard. Only quote a speed
      // when its uncertainty radius fits the entire stopping prism.
      for requested in [profile.speedCap, 2.4, 1.8, 1.2, 0.8, 0.5, 0.3, 0.15, 0.06] {
        let clearance = pose.sweepBound(
          age: age, speed: requested, braking: brake, wind: profile.wind)
        let proof = min(
          range, requested * (0.35 + age) + requested * requested / (2 * brake) + 0.05)
        let free = map.freeTravel(from: p, along: v, halfExtents: nominal + clearance, limit: proof)
        guard free > 0 else { continue }
        best = max(
          best,
          pose.motionLimit(
            age: age, clearance: clearance, travel: free, braking: brake,
            cap: min(profile.speedCap, requested), wind: profile.wind))
        if best >= requested * pose.confidence { break }
      }
      return best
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
    if pose.source == .gps {
      guard
        map.preservesClearance(
          from: p, to: p + direction * max(0.5, speed), halfExtents: nominal + lowRadius,
          provedBy: remembered)
      else { return hover }
    }
    let cycle = (now - start).truncatingRemainder(dividingBy: 8)
    let pitch = returning ? -0.85 : speed < 0.4 || cycle < 3.8 ? -0.08 : -0.91
    let move = min(speed, range * 1.2)
    return .init(
      phase: returning ? .goHome : .explore, velocity: direction * move, gimbalPitch: pitch)
  }
}
