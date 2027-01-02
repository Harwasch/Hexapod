import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func resumeAndReturn() async throws {
  try await checkResumeAndReturn(DroneExplorer())
}

private func checkResumeAndReturn(_ explorer: isolated DroneExplorer) throws {
  let w = SimulatedWorld()
  let scan = w.spinScan()
  let profile = SimulatedWorld.profile
  try explorer.begin(scan: scan, space: w.space, profile: profile, resume: nil)
  let a = SimulatedWorld.pose(at: Point(-0.7, 1.2, 0), yaw: 0)
  let b = SimulatedWorld.pose(at: Point(0.7, 1.2, 0), yaw: 0)
  explorer.observe(w.depth(camera: a, time: 1))
  explorer.observe(w.depth(camera: b, time: 2))
  let share = explorer.progress().coverage
  #expect(share > 0 && share < 1)
  let saved = try explorer.saved()
  try explorer.begin(scan: scan, space: w.space, profile: profile, resume: saved)
  #expect(explorer.progress().coverage == share)
  var t = Telemetry(receivedAt: 3, flight: .flying, motorsOn: true, batteryPercent: 90)
  var pose = PoseEstimate(time: 2.8, state: .locked, body: a, error: 0.02, confidence: 0.88)
  #expect(explorer.wish(pose: pose, telemetry: t, now: 3).phase == .turn)
  t.batteryPercent = 23
  #expect(explorer.wish(pose: pose, telemetry: t, now: 3.1).phase == .goHome)
  // A person's "Come home" does the same with a full battery, and keeps doing it.
  try explorer.begin(scan: scan, space: w.space, profile: profile, resume: saved)
  t.batteryPercent = 90
  #expect(explorer.wish(pose: pose, telemetry: t, now: 3).phase == .turn)
  explorer.comeHome()
  for now in [3.1, 3.2] { #expect(explorer.wish(pose: pose, telemetry: t, now: now).phase == .goHome) }
  pose.time = 2.5
  #expect(explorer.wish(pose: pose, telemetry: t, now: 3.3).phase == .hover)
  // Keep this throw out of the async expectation macro. In Swift 6.2
  // release builds ASan reports an out-of-bounds write in that expansion.
  do {
    try explorer.begin(scan: scan, space: w.space, profile: profile, resume: Data([1, 2]))
    Issue.record("Accepted a corrupt checkpoint")
  } catch is DecodingError {}
  #expect(
    explorer.freeSpace().freeTravel(
      from: a.position, along: .init(1, 0, 0),
      halfExtents: .zero, limit: 1) == 0)
}

@Test func doorwaySwitch() throws {
  let w = SimulatedWorld(home: 1)
  let spin = w.spinScan()
  for through in [true, false] {
    var space = w.space
    space.throughDoorways = through
    var s = Survey(volume: Volume(space: space, launch: spin.launch.position))
    for frame in spin.keyframes { s.observe(frame.depth, spin: true) }
    try s.volume.mesh(spin)
    let end = w.doorway! - Point(0, 0, 0.4)
    let p = Point(0, 1, 0)
    // The hall extends past the phone's 5 m cutoff. No-return pixels leave
    // the opening unknown until a drone view actually sees through.
    #expect(!s.volume.clear(p, end, .init(repeating: 0.17)))
    s.observe(w.depth(camera: SimulatedWorld.pose(at: p, yaw: 0), width: 192, height: 108, time: 1))
    #expect(s.volume.clear(p, end, .init(repeating: 0.17)) == through)
  }
}

@Test func routeAroundBarrierAndConcaveBoundary() {
  var space = SimulatedWorld().space
  space.outline = [
    .init(-2, -2), .init(2, -2), .init(2, 2), .init(0, 2), .init(0, 1), .init(-2, 1),
  ]
  #expect(space.valid)
  var map = Volume(space: space, launch: .zero)
  for x: Int32 in -12...12 {
    for y: Int32 in 0...14 {
      for z: Int32 in -12...12 { map.mark(Key(x, y, z), solid: x == 0 && z > -4) }
    }
  }
  let p = Point(-1, 1, 0)
  let q = Point(1, 1, 0)
  let h = Point(repeating: 0.24)
  #expect(!map.fits(.init(-1, 1, 1.6), h))
  #expect(!map.clear(p, q, h))
  let route = Routes(map: map, box: h, from: p, home: q).path(to: q)
  #expect(route.count > 1)
  #expect(route.last == q)
  for (a, b) in zip([p] + route, route) { #expect(map.clear(a, b, h)) }
}

@Test func persistentJumpNeverAgesIntoALock() async throws {
  let w = SimulatedWorld()
  let e = DroneExplorer()
  try await e.begin(
    scan: w.spinScan(), space: w.space, profile: SimulatedWorld.profile, resume: nil)
  for time in 1...5 {
    let pos = Point(time == 1 ? 0 : 2, 1.2, 0)
    let pose = PoseEstimate(
      time: Double(time), state: .locked,
      body: SimulatedWorld.pose(at: pos, yaw: 0), error: 0.02, confidence: 0.9)
    let t = Telemetry(receivedAt: Double(time), flight: .flying, motorsOn: true, batteryPercent: 90)
    let wish = await e.wish(pose: pose, telemetry: t, now: Double(time))
    if time == 1 {
      #expect(wish.phase == .turn)
    } else if time < 4 {
      #expect(wish.phase == .hover)
    } else {
      #expect(wish.phase == .land)
    }
  }
}

@Test func saveEnoughToRetraceTheDetourAfterTheSweep() {
  // Two 2.2 m legs with a turn each cost 24 s in each direction.
  let detour = FlightBudget.travel(from: .zero, path: [.init(2.2, 0, 0), .init(2.2, 0, 2.2)])
  #expect(detour == 24)
  #expect(!FlightBudget.canSurvey(remaining: 105, returnSeconds: 20, detour: detour))
  #expect(FlightBudget.canSurvey(remaining: 120, returnSeconds: 20, detour: detour))
}

@Test func aTourThatNeitherMovesNorTakesPicturesEnds() {
  var idle = Standstill()
  func ends(_ x: Double, _ pictures: Int, at now: Double) -> Bool {
    idle.lasts(at: [x, 1, 0], pictures: pictures, now: now)
  }
  var seen = [ends(0, 0, at: 0), ends(0.1, 0, at: 39)]
  // A picture counts as progress, and so does a real move.
  seen += [ends(0.1, 1, at: 41), ends(0.1, 1, at: 80), ends(0.5, 1, at: 82)]
  // Hovering to and fro does not.
  seen += [ends(0.4, 1, at: 121), ends(0.6, 1, at: 123)]
  #expect(seen == [false, false, false, false, false, false, true])
}

/// A pause, or a moment without pictures, is no reason to give the room up.
@Test func aPauseDoesNotEndTheRoom() async throws {
  try await checkPause(DroneExplorer(tour: true, still: true))
}

private func checkPause(_ explorer: isolated DroneExplorer) async throws {
  let world = SimulatedWorld()
  var profile = SimulatedWorld.profile
  profile.wind = 0
  let proposal = AreaProposal(
    id: "room", name: "Room", source: .spin, outline: world.space.outline, error: 0.05)
  let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 0))
  let mission = Mission(
    scan: [area], mayFly: [area], launches: [world.launch.position],
    heightLimit: world.space.ceiling)
  try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space, profile: profile,
    resume: nil)
  let body = SimulatedWorld.pose(at: [0, 1.232, 0], yaw: 0)
  var asked = 0
  var gap = 0.0
  for tick in 0..<200 {
    let now = 1 + Double(tick) * 0.1 + gap
    let pose = PoseEstimate(
      time: now, state: .locked, body: body, camera: body, velocity: .zero, error: 0.01,
      confidence: 1, velocityError: 0.01)
    let telemetry = Telemetry(
      receivedAt: now, flight: .flying, motorsOn: true, batteryPercent: 90, height: 1.2,
      velocity: .zero, gimbalPitch: 0)
    let wish = explorer.wish(pose: pose, telemetry: telemetry, now: now)
    #expect(wish.phase != .goHome && wish.phase != .land, "\(tick)")
    let moves = wish != FlightWish(phase: .hover)
    if gap > 0, moves { asked += 1 }
    // Paused for fifteen seconds in the middle of a move, and then on.
    if tick > 20, gap == 0, moves { gap = 15 }
  }
  #expect(gap > 0 && asked > 20)
  // On the way home the goal is home. In the tour there is none.
  let goal = explorer.goalPosition
  #expect(goal == nil)
}
