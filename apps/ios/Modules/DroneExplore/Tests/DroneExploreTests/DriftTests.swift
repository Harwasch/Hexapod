import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func padDriftNeedsTheWholeRisingShaft() async throws {
  try await checkPad(DroneExplorer())
}

private func checkPad(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  let scan = world.spinScan(rgb: false, extended: true)
  try explorer.begin(scan: scan, space: world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = explorer.freeSpace()
  let p = scan.launch.position
  func travel(_ direction: Point, _ length: Double) -> Double {
    map.freeTravel(from: p, along: direction, halfExtents: Point(0.32, 0.18, 0.32), limit: length)
  }
  #expect(travel([0, 1, 0], 1.2) == 1.2)
  #expect(travel([0.8, 0.6, 0], 0.01) == 0.01)
  #expect(travel([0.8, 0.6, 0], 0.05) == 0)
  #expect(travel([1, 0, 0], 0.01) == 0)
  #expect(travel([-0.8, -0.6, 0], 0.01) == 0)
}

private let east = Point(1, 0, 0)
private func step(
  _ control: inout DriftControl, time: Double, visual: Point? = .zero,
  fc: Point = .zero, p: Point = .zero, aim: Point = east,
  stamp: Double? = nil, cap: Double = 1
) -> FlightWish {
  control.shape(
    .init(phase: .explore, velocity: aim * 0.62, turn: 0.4), position: p,
    visual: visual, controller: fc, picture: stamp ?? time, telemetry: time, now: time
  ) { _, requested in min(cap, requested) }
}

@Test func twoIndependentQuietSamplesPrecedeMotionAndReversal() {
  var d = DriftControl()
  let first = step(&d, time: 0)
  #expect(first.phase == .hover && first.turn == 0)
  let reused = step(&d, time: 0.1, stamp: 0)
  #expect(reused.velocity == .zero)
  let start = step(&d, time: 0.2)
  #expect(start.velocity.x == 0.62 && abs(start.turn) <= 0.1)
  let brake = step(&d, time: 0.3, visual: east * 0.45, fc: east * 0.48, aim: -east)
  #expect(brake.phase == .hover && brake.velocity == .zero)
  let stop = step(&d, time: 0.4, aim: -east)
  #expect(stop.velocity == .zero)
  let departing = step(&d, time: 0.5, aim: -east, cap: 0.16)
  #expect(departing.velocity.x == -0.16)
}

@Test func noiseBendsOnlyThroughTheSharedCone() {
  var d = DriftControl()
  let visual = Point(0.045, 0.012, 0)
  let controller = Point(0.053, 0.019, 0)
  for i in 0...2 {
    let held = step(&d, time: Double(i) * 0.1, visual: visual, fc: controller)
    #expect(held.phase == .hover)
  }
  let move = step(&d, time: 0.31, visual: visual, fc: controller)
  #expect(move.velocity.length > 0.6 && move.turn == 0)
  let ray = move.velocity / move.velocity.length
  #expect(ray.x > (visual / visual.length).x)
  for v in [visual, controller] { #expect((v * ray).sum() >= cos(0.1) * v.length) }
  #expect(atan2(0.06, DriftControl.cruise) < 0.1)
}

@Test func opposedMeasurementsExpireWithoutSendingMotion() {
  var d = DriftControl()
  for i in 0...20 {
    let held = step(&d, time: Double(i) / 10, visual: east * 0.04, fc: -east * 0.05)
    #expect(held.velocity == .zero && held.turn == 0)
    #expect(d.expired == (i == 20))
  }
}

@Test func stationCorrectionNeedsMotionTowardTheAnchorAndFreshProof() {
  var d = DriftControl()
  _ = step(&d, time: 0, visual: -east * 0.05)
  let correction = step(&d, time: 0.55, visual: -east * 0.05, p: east * 0.08)
  #expect(correction.velocity.x < 0 && correction.velocity.length <= 0.05)
  let blocked = step(&d, time: 0.65, visual: -east * 0.05, p: east * 0.08, cap: 0)
  #expect(blocked.velocity == .zero)
  let bad = step(&d, time: 0.75, visual: Point(.nan, 0, 0))
  #expect(bad.velocity == .zero)
  let late = step(&d, time: 1, stamp: 0.2)
  #expect(late.phase == .hover)
}

@Test func refusalTraceVelocitiesRequireBothChecks() {
  // F refusal at evaluated = 4.50 s. Takeoff momentum still points up.
  let fc = Point(-0.0005326362624453865, 0.17277294584289857, 0.00022302380964358875)
  let visual = Point(-0.0017450341075897604, 0.3247088255873073, 0.0010083485550182617)
  #expect(DriftControl.ray(toward: east, visual: visual, controller: fc) == nil)
  #expect(DriftControl.ray(toward: [0, 1, 0], visual: visual, controller: fc) != nil)
}

@Test func unknownVelocityIsNotAQuietObservation() {
  var d = DriftControl()
  for i in 0...20 {
    let held = step(&d, time: Double(i) / 10, visual: nil)
    #expect(held.phase == .hover && held.turn == 0 && held.velocity == .zero)
  }
  #expect(d.expired)
}

@Test func chosenSpeedRequiresAProvedStopOnTheActualRay() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let p = Point(0, 1.3, 0)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  let pose = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body, velocity: .zero, error: 0.015,
    confidence: 0.9)
  var telemetry = Telemetry(receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 90)
  func speed() -> Double {
    DriftControl.speed(
      direction: east, request: 0.62, pose: pose, telemetry: telemetry,
      profile: SimulatedWorld.profile, map: map, now: 1.1)
  }
  #expect(speed() == 0)
  for x: Int32 in -12...16 {
    for y: Int32 in 0...16 {
      for z: Int32 in -12...12 {
        map.mark(Key(x, y, z), solid: false)
      }
    }
  }
  #expect(speed() == 0)  // no controller reading
  telemetry.height = p.y - world.launch.position.y
  telemetry.velocity = .zero
  let clear = speed()
  #expect(clear > 0 && clear <= 0.62)
  map.mark(Key(p + east * 0.62), solid: true)
  #expect(speed() == 0)
}

private struct RefusalSample: Decodable {
  struct Measurement: Decodable {
    let visual, controller: Point?
    let measured: Telemetry
    let position: Point
  }
  let evaluated: Double
  let flight: Telemetry.Flight
  let velocity: Point
  let turn: Double
  let refusal: Measurement?
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["DRIFT_TRACE"] != nil))
func measuredVelocitiesNeverProduceAnIllegalBend() throws {
  let path = try #require(ProcessInfo.processInfo.environment["DRIFT_TRACE"])
  let decoder = JSONDecoder()
  let lines = try Data(contentsOf: URL(fileURLWithPath: path)).split(separator: 10)
  var samples = 0
  var moving = 0
  var incompatible = 0
  for line in lines {
    let row = try decoder.decode(RefusalSample.self, from: line)
    guard row.flight == .flying, let fix = row.refusal, row.velocity.length > 0,
      let visual = fix.visual, let fc = fix.controller
    else { continue }
    samples += 1
    if visual.length > 0.03 && fc.length > 0.03
      && (visual * fc).sum() < visual.length * fc.length * cos(0.2)
    {
      incompatible += 1
    }
    guard
      let ray = DriftControl.ray(
        toward: row.velocity / row.velocity.length, visual: visual, controller: fc)
    else { continue }
    moving += 1
    for measured in [visual, fc] where measured.length > 0.03 {
      #expect((ray * measured).sum() >= measured.length * cos(0.1))
    }
  }
  print(
    "DroneTracker velocity pairs", samples, "compatible forward bends", moving, "disjoint cones",
    incompatible)
  #expect(samples > 400 && moving > 0 && incompatible > 0)
}

@Test func controllerVelocityUsesGuardRotationAndQuietGate() {
  var body = SimulatedWorld.pose(at: .zero, yaw: .pi / 2)
  body.rotation *= 1.00004
  let v = DriftControl.worldVelocity([0, 0, -0.03], body: body)
  #expect((v - east * 0.03).length < 1e-12)
  var d = DriftControl()
  _ = step(&d, time: 0, visual: -east * 0.05)
  let firstQuiet = step(&d, time: 0.55, p: east * 0.08)
  #expect(firstQuiet.phase == .hover)
}

@Test func turnWhileDriftingCannotVetoBraking() {
  var d = DriftControl()
  let wish = d.shape(
    .init(phase: .turn, turn: -0.4), position: .zero,
    visual: east * 0.04, controller: east * 0.05, picture: 0, telemetry: 0, now: 0
  ) { _, _ in
    Issue.record("no translation during a pivot")
    return 0
  }
  #expect(wish.velocity == .zero && wish.turn < 0 && abs(wish.turn) < 0.1)
}

@Test func transitionOnlyAsksAfterSettlingAndAdaptsToTheActualRefusal() {
  var response = GuardResponse()
  func request(at t: Double, wait: Double = 0.6, proof: Double = 0.12) -> FlightWish? {
    response.transition(
      .init(phase: .explore, velocity: east, turn: 0.5),
      waited: wait, visual: Point(0, 0, 0.04), controller: Point(0, 0, 0.05), sigma: 0.01,
      now: t
    ) { _, _ in proof }
  }
  #expect(request(at: 1) == nil)
  response.observe(.explorer, at: 1)
  #expect(request(at: 1.01, wait: 0.2) == nil)
  #expect(request(at: 1.02, proof: 0) == nil)
  #expect(request(at: 1.16) == nil)
  response.observe(.explorer, at: 2)
  let ask = request(at: 2.1)
  #expect(ask?.velocity == east * 0.12 && ask?.turn == 0)
  #expect(request(at: 2.11) == nil)
  response.observe(.explorer, at: 2.11)
  #expect(request(at: 2.2) != nil)
  response.observe(.blocked, at: 2.21)
  response.observe(.explorer, at: 3)
  #expect(request(at: 3.1) == nil)
}

@Test func conflictRequiresFreshSettlingWithoutExtendingTheClock() {
  var d = DriftControl()
  _ = step(&d, time: 0)
  d.brake()
  #expect(step(&d, time: 0.1).velocity == .zero)
  d.brake()
  #expect(d.waited(at: 1.5) == 1.5)
  #expect(step(&d, time: 2.1).velocity == .zero)
  #expect(d.expired)
}

@Test func clearAlongWishCanStillFailTheVisualBrakeOrAltitudeCheck() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let p = Point(0, 1.28, 0)
  for x: Int32 in -8...8 {
    for y: Int32 in 4...11 {
      for z: Int32 in -4...3 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  func speed(rate: Point, discrepancy: Double) -> Double {
    let fix = PoseEstimate(
      time: 0, state: .locked, body: body, camera: body, velocity: rate,
      error: 0.02, confidence: 0.9)
    let telemetry = Telemetry(
      receivedAt: 0, flight: .flying, motorsOn: true, batteryPercent: 90,
      height: p.y - world.launch.position.y + discrepancy, velocity: .zero)
    return DriftControl.speed(
      direction: Point(1, 0, 0), request: 0.05, pose: fix, telemetry: telemetry,
      profile: SimulatedWorld.profile, map: map, now: 0)
  }
  #expect(speed(rate: .zero, discrepancy: 0) > 0)
  #expect(speed(rate: Point(0, 0, 0.24), discrepancy: 0) == 0)
  #expect(speed(rate: .zero, discrepancy: 0.3) == 0)
}

@Test func bothMeasuredStopsMustFitTheConfirmedOutlineEvenWhenTheWishIsShort() throws {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let p = Point(0, 1.28, 0)
  for x: Int32 in -12...12 {
    for y: Int32 in 1...15 {
      for z: Int32 in -12...12 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let lot = AreaProposal(
    id: "lot", name: "room", source: .parcel,
    outline: [[-2, -2], [1.05, -2], [1.05, 2], [-2, 2]], error: 0.1)
  let area = try #require(lot.confirmedByPersonPress(shown: lot, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: 3)
  map.mission = mission
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  func allowed(_ visual: Double, _ fc: Double, requested: Double = 0.04) -> Double {
    let fix = PoseEstimate(
      time: 1, state: .locked, body: body, camera: body, velocity: east * visual,
      error: 0.02, confidence: 0.9)
    let t = Telemetry(
      receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 90,
      height: p.y - map.launch.y, velocity: east * fc)
    return DriftControl.speed(
      direction: east, request: requested, pose: fix, telemetry: t,
      profile: SimulatedWorld.profile, map: map, now: 1)
  }
  #expect(allowed(0, 0) > 0)
  #expect(allowed(0.3, 0) == 0)
  #expect(allowed(0, 0.3) == 0)
  let slower = allowed(0, 0, requested: 0.6)
  #expect(slower > 0 && slower < 0.3)
  #expect(allowed(0, .nan) == 0)
}
