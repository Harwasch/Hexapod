import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

// The test pilot knows the simulated site. Only the tracking actor is blind.
private struct SiteGeometry: FreeSpace {
  let world: SimulatedWorld
  let now: Double
  var ceiling: Double? { world.space.ceiling }
  func landingShaft(at p: XYZ, halfExtents h: XYZ) -> LandingShaft {
    let floor = world.groundHeight(x: p.x)
    let foot = XYZ(p.x, floor, p.z)
    guard
      !world.boxes.dropFirst().contains(where: { $0.intersects(from: p, to: foot, halfExtents: h) })
    else { return .blocked }
    return .clear(surfaceHeight: floor, seenAt: now)
  }
  func freeTravel(from p: XYZ, along v: XYZ, halfExtents h: XYZ, limit: Double) -> Double {
    let end = p + v * limit
    if end.y < p.y && end.y - h.y <= world.groundHeight(x: end.x) + h.x * abs(world.slope) {
      return 0
    }
    if world.boxes.dropFirst().contains(where: { $0.intersects(from: p, to: end, halfExtents: h) })
    {
      return 0
    }
    return limit
  }
}

private func path(_ site: SimulatedWorld.Site) -> [XYZ] {
  let home = XYZ(0, 1.32, 0)
  switch site {
  case .factory: return [XYZ(1, 2.5, 0), XYZ(40, 2.5, 0), XYZ(40, 2.5, 4), XYZ(0, 2.5, 4), home]
  case .property: return [XYZ(0, 3, 0), XYZ(-28, 3, 0), XYZ(-28, 3, 5), XYZ(0, 3, 5), home]
  case .barn: return [XYZ(0, 1.38, -4.45), XYZ(1.35, 1.65, -4.45), XYZ(0, 1.4, -3), home]
  case .courtyard:
    return [XYZ(1.8, 1.55, -2), XYZ(1.8, 2.8, 1.7), XYZ(-1.8, 2.25, 1.7), XYZ(-1.8, 1.6, -2), home]
  }
}

private func survey(_ drone: isolated SimulatedDrone, _ site: SimulatedWorld.Site) throws
  -> [SimulationState]
{
  let world = drone.state().truth.world
  var guardCore = FlightGuardCore(profile: drone.profile)
  _ = drone.connect()
  let points = path(site)
  var target = 0
  var launched = false
  var finished = false
  var start = 0.0
  var returnTime = 0.0
  var frames = [SimulationState]()
  for step in 0..<8800 {
    let s = drone.advance()
    guard !s.contact else { throw DroneFailure.refused("Contact at \(s.truth.body.position)") }
    let p = s.truth.body
    let yaw = -2 * atan2(p.rotation.y, p.rotation.w)
    let truth = PoseEstimate(
      time: s.now, state: .locked, body: p, camera: s.truth.camera, velocity: s.truth.velocity,
      error: 0, confidence: 1)
    var wish = FlightWish(phase: .hover, gimbalPitch: -0.86)
    if s.flight == .flying && s.telemetry.flight == .flying {
      if start == 0 { start = s.now }
      let elapsed = s.now - start
      if elapsed > 8 && !s.faults.contains(.gust) { drone.inject(.gust) }
      if elapsed > 14 && !s.faults.contains(.gpsJump) { drone.inject(.gpsJump) }
      if site != .factory && (9..<15).contains(elapsed) {
        // Pause the route and deliberately face the simulated sun.
        let angle = 1.15 - yaw
        wish = FlightWish(
          phase: .turn, turn: 2 * atan2(sin(angle), cos(angle)), gimbalPitch: 0.48)
      } else if target == points.count {
        if returnTime == 0 { returnTime = s.now }
        wish = FlightWish(
          phase: s.now - returnTime > 5 ? .land : .turn, turn: 2 * atan2(-sin(yaw), cos(yaw)),
          gimbalPitch: -0.86)
      } else if elapsed >= 2 {
        let delta = points[target] - p.position
        let d = distance(delta)
        let angle = atan2(delta.x, -delta.z) - yaw
        let turn = hypot(delta.x, delta.z) > 0.18 ? 2 * atan2(sin(angle), cos(angle)) : 0
        let pitch =
          (site != .factory && elapsed > 5 && elapsed < 9)
          ? 0.48 : -0.55 + 0.29 * sin(elapsed * 0.36)
        wish = FlightWish(
          phase: .explore, velocity: delta * min(1.6, 0.5 / max(0.001, d)), turn: turn,
          gimbalPitch: pitch)
        if d < 0.095 { target += 1 }
      }
      if step % 2 == 0, s.video != nil { frames.append(s) }
    }
    let cmd = guardCore.step(
      now: s.now, wish: wish, pose: truth, telemetry: s.telemetry, pictureAt: s.now,
      space: SiteGeometry(world: world, now: s.now), appAt: s.now,
      command: launched ? .none : .takeOff, returnSeconds: 240)
    if cmd.landed && launched {
      finished = true
      break
    }
    switch cmd.action {
    case .none: break
    case .takeOff:
      try drone.takeOff()
      launched = true
    case .land: try drone.land()
    case .confirmLanding: throw DroneFailure.refused("Unexpected landing confirmation")
    case .forceLand: try drone.forceLand()
    }
    drone.setSticks(cmd.sticks)
    if let angle = cmd.gimbalPitch { try drone.setGimbal(pitch: angle) }
  }
  let last = drone.state()
  guard finished, target == points.count, last.flight == .grounded, !frames.isEmpty else {
    throw DroneFailure.refused("Incomplete \(site) leg \(target) at \(last.truth.body.position)")
  }
  try drone.disconnect()
  return frames
}

private func illuminate(_ view: inout CameraFrame, _ time: Double) {
  // A soft moving shadow edge, exposure changes and read noise on
  // top of the renderer's sun washout.
  var y = view.luma
  var rng = UInt32(time * 1000)
  let edge = Int(240 + 320 * sin(time * 0.7))
  let gain = Int(235 + 51 * cos(time * 0.47))
  for i in y.indices {
    rng = rng &* 1_664_525 &+ 1_013_904_223
    let light = min(256, max(150, 206 + (i % 480) - edge + (i / 480) / 4))
    y[i] = UInt8(clamping: (Int(y[i]) * light * gain / 65536) + Int(rng >> 29) - 4)
  }
  view.luma = y
}

private func outdoorRun(_ site: SimulatedWorld.Site, _ out: String) async throws {
  let world = SimulatedWorld(site: site, seed: 313)
  let states = try await survey(SimulatedDrone(world: world), site)
  let anchor = try #require(
    GPSMeasurement(
      time: 0, latitude: 43, longitude: -115, altitude: 500, horizontalError: 0.1,
      verticalError: 0.2))
  let tie = try #require(
    GlobeTie(origin: anchor, spinOrigin: .zero, heading: 0.36, headingError: 0.003))
  try await score(DroneTracker(globeTie: tie), site, out, tie, states)
}

private func score(
  _ tracker: isolated DroneTracker, _ site: SimulatedWorld.Site, _ out: String, _ tie: GlobeTie,
  _ states: [SimulationState]
) throws {
  try tracker.begin(
    scan: states[0].truth.world.spinScan(rgb: false), profile: SimulatedWorld.profile)
  var csv =
    "flight,t,x,y,z,px,py,pz,confidence,error,ms,rss,returning,speed,state,delay,depth,usable,far,textured,glare,jump,sky,keys,points,loops,rays,metric,anchor,path,sigma,gain,bx,bz\n"
  var worst = 0.0
  var falseSky = 0
  var maps = 0
  var locked = 0
  var glare = 0

  var depthErrors = [Double]()
  var depthClaims = [Double]()
  for (i, s) in states.enumerated() {
    guard let video = s.video else { continue }
    if video.glare { glare += 1 }
    var view = video.picture(rgb: false)
    view.picture.time = s.now
    illuminate(&view.picture, s.now)
    let fix = s.gps
    if i % 5 == 0, let coord = tie.globe(position: fix.position, time: s.now, error: fix.error) {
      tracker.observeGPS(coord)
    }
    let start = DispatchTime.now().uptimeNanoseconds
    let pose = tracker.track(view.picture, telemetry: s.telemetry)
    let depth = tracker.takeDepth()
    let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
    let p = video.body.position
    let q = pose.body?.position ?? XYZ(repeating: .nan)
    let e = distance(p - q)

    if pose.usableLock {
      worst = max(worst, e)
      locked += 1
    }
    var sky = 0
    if let depth {
      maps += 1
      #expect((0...1).contains(depth.texture ?? .nan))
      for (j, d) in depth.metres.enumerated() where d > 0 {
        let x = (2 * (j % depth.width) + 1) * 480 / (2 * depth.width)
        let y = (2 * (j / depth.width) + 1) * 270 / (2 * depth.height)
        let z = view.depth.metres[y * 480 + x]
        if z == 0 {
          sky += 1
        } else {
          depthErrors.append(Double(abs(z - d) / z))
          depthClaims.append(depth.relativeError)
        }
      }
    }
    falseSky += sky
    let stats = tracker.mapStats!
    csv +=
      "0,\(s.now),\(p.x),\(p.y),\(p.z),\(q.x),\(q.y),\(q.z),\(pose.confidence),\(pose.error),\(ms),0,0,\(distance(video.velocity)),\(pose.state.rawValue),\(s.now-video.time),\(depth == nil ? 0:1),\(pose.usableLock ? 1:0),\(distance(p)>5 ? 1:0),\(hasTexture(view.picture) ? 1:0),\(video.glare ? 1:0),\(s.faults.contains(.gpsJump) ? 1:0),\(sky),\(stats.keyframes),\(stats.landmarks),\(stats.loops),\(stats.bearings),\(stats.metric),\(stats.anchored),\(stats.path),\(stats.sigma),\(stats.speedScale),\(stats.bias.x),\(stats.bias.z)\n"
  }
  try csv.write(toFile: out + "/site-\(site.rawValue).csv", atomically: true, encoding: .utf8)
  let log = FlightLog()
  print(
    "site", site, states.count, "lock", locked, "worst", worst, "maps", maps, "sky", falseSky,
    "depth", depthErrors.count, log.percentile(depthErrors, 0.5), log.percentile(depthClaims, 0.5))
  #expect(locked > 0 && maps > 0)
  #expect(worst <= 0.2)
  #expect(log.percentile(depthErrors, 0.5) < log.percentile(depthClaims, 0.5))
  #expect(falseSky == 0)
  if site != .factory { #expect(glare > 0) }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["OUTDOOR_OUT"] != nil))
func outdoor() async {
  for site in SimulatedWorld.Site.allCases {
    do { try await outdoorRun(site, ProcessInfo.processInfo.environment["OUTDOOR_OUT"]!) } catch {
      Issue.record("Outdoor \(site) failed \(error)")
    }
  }
}
