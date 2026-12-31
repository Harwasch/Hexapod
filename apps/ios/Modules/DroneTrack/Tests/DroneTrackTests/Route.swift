import DroneExplore
import DroneKit
import DroneSimulated
import Foundation
import Testing

typealias XYZ = SIMD3<Double>

// Independent test pilot. Only simulator truth drives the route, never a tracker
// estimate. A failure must not shorten or otherwise change the benchmark.
private struct Geometry: FreeSpace {
  let world: SimulatedWorld
  func freeTravel(from p: XYZ, along v: XYZ, halfExtents h: XYZ, limit: Double) -> Double {
    var clear = limit
    for box in world.boxes {
      if box.high.y == 0 && p.y < 0.4 && v.y >= 0 { continue }
      if !box.intersects(from: p, to: p + v * clear, halfExtents: h) { continue }
      var lo = 0.0
      var hi = clear
      for _ in 0..<10 {
        let mid = (lo + hi) / 2
        if box.intersects(from: p, to: p + v * mid, halfExtents: h) { hi = mid } else { lo = mid }
      }
      clear = lo
    }
    return clear
  }
}

struct Sample: Sendable {
  let time: Double
  let video: Exposure
  let telemetry: Telemetry
  let returning: Bool
}

private func route(_ w: SimulatedWorld, _ pass: Int) -> [XYZ] {
  let width = w.space.outline[1].x
  let back = w.space.outline[2].y
  let far = w.space.outline[0].y
  let h = pass % 2 == 0 ? 1.38 : 1.56
  let home = XYZ(0, 1.26, 0)
  let left = 0.74 - width
  let right = width - 0.63
  var points = [XYZ(left, h, -back + 0.65)]
  // Home 3's doorway is physically sealed by an oak panel.
  if let door = w.doorway, w.home != 3 {
    let x = door.x
    let approach = XYZ(x, h, door.z + 0.75)
    let inside = XYZ(x, h, door.z - 0.78)
    points += [approach, inside, XYZ(x, h, far + 0.68)]
    if w.home != 1 {
      let high = w.home == 6 ? 1.8 : 1.5
      points += [
        XYZ(left, high, far + 0.72), XYZ(left, high, door.z - 0.8),
        XYZ(right, high, door.z - 0.8), XYZ(right, high, far + 0.72),
      ]
    }
    points += [inside, approach]
  }
  points += [
    XYZ(right, h, -back + 0.68), XYZ(right, 1.39, back - 0.69),
    XYZ(left, h, back - 0.65), XYZ(left, 1.59, 0), XYZ(0, 1.74, -back + 0.7),
    XYZ(width - 1.23, 1.35, back - 0.83), home,
  ]
  if pass % 2 != 0 { points = Array(points.dropLast().reversed()) + [home] }
  return points
}

func sortie(_ world: SimulatedWorld, _ scan: SpinScan, seconds: Double, offset: Double = 0)
  async throws -> [Sample]
{
  let drone = SimulatedDrone(world: world)
  let explorer = DroneExplorer()
  let profile = drone.profile
  try await explorer.begin(scan: scan, space: world.space, profile: profile, resume: nil)
  var guardCore = FlightGuardCore(profile: profile)
  _ = await drone.connect()
  let geometry = Geometry(world: world)
  var samples = [Sample]()
  var started: Double?
  var target = 0
  var pass = 0
  var path = route(world, pass)
  var homeAt: Double?
  var last = 0.0
  var launched = false
  for step in 0..<11000 {
    let s = await drone.advance(by: 0.05)
    if s.contact {
      throw DroneFailure.refused("Contact in home \(world.home) at \(s.truth.body.position)")
    }
    let p = s.truth.body
    let q = p.rotation
    let yaw = -2 * atan2(q.y, q.w)
    let pose = PoseEstimate(
      time: s.now, state: .locked, body: p, camera: s.truth.camera,
      velocity: s.truth.velocity, error: 0, confidence: 1)
    var wish = FlightWish(phase: .hover)
    if s.flight == .flying && s.telemetry.flight == .flying {
      if started == nil { started = s.now }
      let t = s.now - started!
      if t < 6.5 {
        wish = await explorer.wish(pose: pose, telemetry: s.telemetry, now: s.now)
      } else if let homeAt {
        let a = atan2(-sin(yaw), cos(yaw))
        wish = FlightWish(phase: s.now - homeAt > 5 ? .land : .turn, turn: 2 * a, gimbalPitch: 0)
      } else {
        let diff = path[target] - p.position
        let d = distance(diff)
        let angle = atan2(diff.x, -diff.z) - yaw
        let facing = atan2(sin(angle), cos(angle))
        let pitch = world.home == 7 ? -0.35 + 0.25 * sin(t * 0.49) : -0.18 + 0.37 * sin(t * 0.43)
        wish = FlightWish(
          phase: .explore, velocity: diff * min(1.8, 0.5 / max(0.001, d)),
          turn: 2 * facing, gimbalPitch: pitch)
        if d < 0.075 {
          target += 1
          if target == path.count {
            pass += 1
            if t >= seconds { homeAt = s.now }
            path = route(world, pass)
            target = 0
          }
        }
      }
      if step % 2 == 0, let video = s.video, video.time > last {
        last = video.time
        samples.append(
          Sample(
            time: s.now + offset, video: video, telemetry: s.telemetry, returning: homeAt != nil))
      }
    }
    let command = guardCore.step(
      now: s.now, wish: wish, pose: pose, telemetry: s.telemetry,
      pictureAt: s.now, space: geometry, appAt: s.now, command: launched ? .none : .takeOff)
    if command.landed && launched { break }
    switch command.action {
    case .takeOff:
      try await drone.takeOff()
      launched = true
    case .land: try await drone.land()
    case .confirmLanding: try await drone.confirmLanding()
    case .forceLand: try await drone.forceLand()
    case .none: break
    }
    if let angle = command.gimbalPitch { try await drone.setGimbal(pitch: angle) }
    await drone.setSticks(command.sticks)
  }
  guard let first = samples.first, let last = samples.last, last.returning,
    last.time - first.time >= seconds,
    distance(last.video.body.position - XYZ(0, 1.26, 0)) < 0.18,
    await drone.state().flight == .grounded
  else {
    throw DroneFailure.refused(
      "Route incomplete, home \(world.home), leg \(target), pass \(pass), position \(await drone.state().truth.body.position)"
    )
  }
  try await drone.disconnect()
  return samples
}
