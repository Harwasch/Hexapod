import Foundation
import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func obstructedStartOnlyRequestsABoundedLook() throws {
  let world = SimulatedWorld()
  var s = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  s.volume.ground = false
  let p = Point(0.08, 1.2, 0.08)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  func request(_ look: inout CloseLook, time: Double) -> FlightWish? {
    let fix = PoseEstimate(
      time: time, state: .locked, body: body, camera: body, velocity: .zero, error: 0.02,
      confidence: 0.9)
    let t = Telemetry(
      receivedAt: time, flight: .flying, motorsOn: true, batteryPercent: 90,
      height: p.y - world.launch.position.y, velocity: .zero, gimbalPitch: 0)
    return look.request(s, pose: fix, telemetry: t, profile: SimulatedWorld.profile, now: time, canMove: true)
  }
  var look = CloseLook()
  let camera = SimulatedWorld.pose(at: p, yaw: 0, pitch: 0.32)
  var d = DepthView(
    time: 0, width: 1, height: 1, metres: [2], lens: SimulatedWorld.lens, camera: camera,
    relativeError: 0.01)
  d.positionBound = 0.02
  s.observe(d, spin: true)
  #expect(request(&look, time: 0) == nil)
  d.metres = [0.45]
  d.time = 1
  s.observe(d)
  let ask = request(&look, time: 1)
  let first = try #require(ask)
  #expect(first.phase == .hover && first.velocity == .zero && first.turn == 0)
  #expect((first.gimbalPitch ?? 0) > 0 && (first.gimbalPitch ?? 1) <= 0.035)
  #expect(request(&look, time: 2.6) == nil)
  #expect(request(&look, time: 10) == nil)
}

@Test func lateralLookNeedsBothAHomeRouteAndRoomToStop() throws {
  let world = SimulatedWorld()
  var s = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  s.volume.ground = false
  let p = Point(0.08, 1.2, 0.08)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  let fix = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body, velocity: .zero, error: 0.02,
    confidence: 0.9)
  let t = Telemetry(
    receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 90,
    height: p.y - world.launch.position.y, velocity: .zero, gimbalPitch: 0)
  let sweep = try #require(BrakeSweep(
    pose: fix, telemetry: t, profile: SimulatedWorld.profile, launch: world.launch.position, now: 1))
  let inner = sweep.stationBox(speed: 0.15).z
  let outer = sweep.stationBox(speed: 0.2).z
  // Place the near face of a voxel between the two braking envelopes.
  let z = (inner + outer) / 2
  let at = Point(p.x, p.y, z)
  let pose = SimulatedWorld.pose(at: at, yaw: 0)
  var shifted = fix
  shifted.camera = pose
  shifted.body = pose
  for x: Int32 in -9...9 {
    for y: Int32 in 0...15 {
      for z: Int32 in 0...15 { s.volume.mark(Key(x, y, z), solid: false) }
    }
  }
  let obstruction = Key(Point(p.x, p.y, -0.08))
  s.volume.observation = 1
  s.volume.mark(obstruction, solid: true)
  s.newlyClosed = [obstruction]
  var look = CloseLook()
  func ask(_ canMove: Bool) -> FlightWish? {
    look.request(s, pose: shifted, telemetry: t, profile: SimulatedWorld.profile,
      now: 1, canMove: canMove)
  }
  #expect(ask(false)?.phase == .hover)
  let lateral = try #require(ask(true))
  #expect(abs(lateral.velocity.x) == 0.15)
  s.volume.mark(Key(at), solid: true)
  #expect(ask(true)?.phase == .hover)
}

// Real tracker, own walls, 048fc5fbf. Radial returns and registered rays at
// home 7 41.622 s and home 8 43.525 / 45.809 s. The later precise picture
// is a counterfactual. These foreground outliers cannot be ignored on arrival.
@Test func homeFringesNeedANewObservationBeforeMotion() {
  let rays: [(Point, Point, Double, Double, Double, Double, Point)] = [
    ([0.111012, 1.254617, 0.111388], [0.672195, -0.272508, 0.688399],
      1.424112, 1.862576, 0.099775, 0.086434, [0.88, 1.04, 0.88]),
    ([-0.118512, 1.266005, 0.164774], [0.813125, -0.175690, 0.554942],
      1.769884, 2.595504, 0.102952, 0.080253, [0.88, 1.04, 0.88]),
    ([-0.167491, 1.260898, 0.262224], [0.647141, -0.237920, 0.724294],
      1.308732, 2.012233, 0.109647, 0.081465, [0.4, 1.04, 0.88]),
    ([-0.167491, 1.260898, 0.262224], [0.756955, -0.276474, 0.592099],
      1.713843, 3.199926, 0.109647, 0.081465, [0.72, 0.88, 1.04]),
  ]
  let w = SimulatedWorld()
  for (p, u, x, wall, relative, bound, cell) in rays {
    var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
    s.volume.ground = false
    let camera = SimulatedWorld.pose(at: p, yaw: atan2(u.x, -u.z), pitch: asin(u.y))
    var d = DepthView(time: 0, width: 1, height: 1, metres: [Float(wall)],
      lens: SimulatedWorld.lens, camera: camera, relativeError: 0.012)
    d.positionBound = 0.02
    s.observe(d, spin: true)
    // The logged ray can graze the cell. Supply the central ray a dense
    // spin must now have for the initial free-air premise, and use that
    // same central ray for the later counterfactual through observation.
    var central = d
    let v = (cell - p) / (cell - p).length
    central.camera = SimulatedWorld.pose(at: p, yaw: atan2(v.x, -v.z), pitch: asin(v.y))
    s.observe(central, spin: true)
    let k = Key(cell)
    func mobile() -> Bool {
      s.volume.freeTravel(from: cell, along: [0, 1, 0], halfExtents: .zero, limit: 0.001) > 0
    }
    #expect(mobile())
    var rough = d
    rough.time = 1
    rough.positionBound = bound
    rough.relativeError = relative
    rough.metres = [Float(x)]
    s.observe(rough)
    #expect(!mobile())
    #expect(s.newlyClosed.contains(k))
    central.time = 1.4
    s.observe(central)
    #expect(mobile())
    #expect(s.volume.state(Key(p + u * x)) == .solid)
  }
}
