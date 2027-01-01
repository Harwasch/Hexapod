import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

private func gallery(width: Int32) -> Volume {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  for x: Int32 in -10...10 {
    for z in -width..<width {
      for y: Int32 in 3...13 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  return map
}

@Test func oneClearCorridorDoesNotBuyAnotherLook() throws {
  let p = Point(0.8, 1.26, 0), home = Point(-0.8, 1.26, 0)
  let box = Point(repeating: 0.29)
  let narrow = gallery(width: 3)
  #expect(narrow.clear(p, home, box))
  #expect(RoomReturn(from: p, home: home, box: box, map: narrow) == nil)
  var wide = gallery(width: 9)
  let pair = try #require(RoomReturn(from: p, home: home, box: box, map: wide))
  #expect(pair.seconds > FlightBudget.travel(from: p, path: [home]) + FlightBudget.touchdown)
  wide.mark(Key(0, 7, 0), solid: true)
  #expect(!wide.clear(p, home, box))
  #expect(pair.survivor(from: p, box: box, map: wide) == [pair.bend, home])
  wide.mark(Key(pair.bend), solid: true)
  #expect(pair.survivor(from: p, box: box, map: wide) == nil)
  #expect(RoomReturn(from: p, home: home, box: .zero, map: wide) == nil)
}

@Test func aDistantPairCanStillNeedAClosePass() {
  let lens = SimulatedWorld.lens
  var patch = RoomPatch(point: [0, 0, -4], kind: .floor)
  let left = Point(-1, 1.25, 0)
  let right = Point(1, 1.25, 0)
  patch.record(from: left, lens: lens)
  patch.record(from: left, lens: lens)
  #expect(patch.wide?.covered != true)
  patch.record(from: right, lens: lens)
  #expect(patch.wide?.covered == true)
  #expect(patch.fine?.covered != true)
  patch.record(from: [-0.5, 1.25, -2.5], lens: lens)
  patch.record(from: [0.5, 1.25, -2.5], lens: lens)
  #expect(patch.fine?.covered == true)
}

@Test func nextEdgeNeedsNewDetailBothRoutesAndTimeForBoth() throws {
  let w = SimulatedWorld(home: 1, seed: 2)
  let profile = SimulatedWorld.profile
  let scan = w.spinScan(rgb: false, extended: true)
  var survey = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  for frame in scan.keyframes { survey.observe(frame.depth, spin: true) }
  try survey.volume.mesh(scan)
  let map = survey.volume
  let home = w.launch.position + Point(0, 1.2, 0)
  let p = home + Point(0.48, 0, 0)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  let pose = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body, velocity: .zero,
    error: 0.025, confidence: 0.92, velocityError: 0.08)
  let packet = Telemetry(receivedAt: 1, flight: .flying, height: 1.2,
    velocity: .zero, attitude: .zero, gimbalPitch: 0)
  let sweep = try #require(BrakeSweep(pose: pose, telemetry: packet, profile: profile,
    launch: w.launch.position, now: 1.05))
  let box = Point(repeating: 0.35)
  var circuit = RoomCircuit()
  func pick(_ seconds: Double) -> ParallaxLeg? {
    circuit.next(from: p, camera: body, axis: [1, 0, 0], tilt: 0, home: home, box: box,
      survey: survey, profile: profile, sweep: sweep, spread: MotionSpread(),
      remaining: seconds, price: 23, excluded: [], previous: home)
  }
  #expect(pick(400) == nil)
  circuit.refresh(survey, after: 0)
  circuit.observe(body, picture: 1, lens: profile.lens, map: map)
  #expect(pick(60) == nil)
  let leg = try #require(pick(400))
  #expect(leg.stillOpen(in: map))
  #expect(RoomReturn(from: leg.end, home: home, box: box, map: map) != nil)
  #expect((leg.end - home).length > Routes.spacing)
  #expect(leg.bearing != nil && !leg.samples.isEmpty && leg.score > 0)
}

@Test func repeatedFrameCannotRestartTwoSecondsOfRefusals() async throws {
  try await vetoTurn(DroneExplorer())
}

private func vetoTurn(_ explorer: isolated DroneExplorer) throws {
  let w = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(scan: w.spinScan(rgb: false, extended: true), space: w.space,
    profile: SimulatedWorld.profile, resume: nil)
  let p = Point(0.45, 1.26, 0)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  for i in 0...42 {
    let time = Double(i) / 20
    let pose = PoseEstimate(time: Double(i / 2) / 10, state: .locked, body: body,
      camera: body, velocity: .zero, error: 0.02, confidence: 0.92, velocityError: 0.05)
    let telemetry = Telemetry(receivedAt: time, flight: .flying, motorsOn: true, batteryPercent: 94,
      height: 1.2, velocity: .zero, gimbalPitch: 0)
    _ = explorer.wish(pose: pose, telemetry: telemetry, now: time)
    explorer.observeGuard(.blocked, at: time, windAllowance: 0.45)
    let goal = explorer.goalPosition
    if i == 39 { #expect(goal == p) }
  }
  let next = explorer.goalPosition
  #expect(next != p)
}
