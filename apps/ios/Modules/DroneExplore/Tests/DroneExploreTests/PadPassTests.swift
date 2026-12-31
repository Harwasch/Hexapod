import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func padPassIsBoundedAndNeedsARealBaseline() {
  var pass = PadPass()
  let p = Point(0, 1.26, 0)
  let launch = pass.start(at: 0, position: p, home: p, yaw: 0, final: false)
  #expect(launch)
  #expect(pass.destination(at: 2, position: p, home: p).x > 0.18)
  #expect(pass.destination(at: 3, position: p + Point(0.21, 0, 0), home: p).x < -0.18)
  #expect(pass.destination(at: 7, position: p, home: p) == p)
  #expect(pass.expired(at: 8))
  pass.finish()
  let repeatPass = pass.start(at: 9, position: p, home: p, yaw: 0, final: false)
  #expect(!repeatPass)
  pass.rearm(away: 1.4, station: 1)
  let stillAway = pass.start(at: 10, position: p + Point(1, 0, 0), home: p, yaw: 0, final: false)
  #expect(!stillAway)
  let revisit = pass.start(at: 11, position: p, home: p, yaw: 0, final: false)
  #expect(revisit)
  let arrival = pass.start(at: 13, position: p, home: p, yaw: 0, final: true)
  #expect(arrival)
  #expect(!pass.expired(at: 26.99))
  #expect(pass.expired(at: 27))
}

@Test func freshDirectSamplesCannotBeRecycledOrHideMotion() {
  func sample(_ t: Double, _ y: Double = 0, _ error: Double = 0.02) -> Support {
    var s = Support(seen: t)
    s.add(y, sigma: error)
    return s
  }
  let a = sample(1)
  let b = sample(1.2, 0.01).paired(with: a)
  #expect(b.count == 2 && b.seen == 1)
  #expect(sample(1.25).paired(with: b).count == 1)
  #expect(sample(1.41).paired(with: a).count == 1)
  #expect(sample(1).paired(with: a).count == 1)
  #expect(sample(1.1, 0.12).paired(with: a).count == 1)
  #expect(sample(1.1, 0, 0.06).paired(with: a).count == 1)
  #expect(sample(0.1).paired(with: sample(-1)).count == 1)
}

@Test func descentStepNeedsLiveReturnsAndClearReverse() {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: w.launch.position)
  let p = Point(0.08, 1.26, 0.08)
  let box = Point(repeating: 0.3)
  for x: Int32 in -4...4 {
    for z: Int32 in -4...4 {
      for y: Int32 in 2...14 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(map.sampleLower(from: p, box: box, now: 2) == nil)
  let k = Key(p).column
  var s = Support(seen: 1.9)
  s.add(0.01, sigma: 0.06)
  map.support[k] = s
  map.terrain[k] = 0
  #expect(map.sampleLower(from: p, box: box, now: 2) != nil)
  #expect(map.sampleLower(from: p, box: box, now: 3) == nil)
  #expect(map.sampleLower(from: p, box: box, now: 1) == nil)
  map.mark(Key(Point(0.08, 0.88, 0.08)), solid: true)
  #expect(map.sampleLower(from: p, box: box, now: 2) == nil)
  #expect(map.landingShaft(at: p, halfExtents: box) != .clear(surfaceHeight: 0, seenAt: 1.9))
}

@Test func stalledReturnDoesNotHoldAboveAnUnverifiedShaftForever() async throws {
  try await stall(DroneExplorer())
}

private func stall(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld()
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: Point(0.35, 1.232, 0), yaw: 0)
  for i in 0...11 {
    let t = Double(i)
    let pose = PoseEstimate(time: t, state: .locked, body: body, error: 0.02, confidence: 0.9)
    let telemetry = Telemetry(receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 24)
    let wish = explorer.wish(pose: pose, telemetry: telemetry, now: t)
    if i == 0 { #expect(wish.phase == .goHome) }
    if i == 11 {
      #expect(wish.phase == .land)
      let pending = explorer.awaitingGuardLanding
      #expect(pending)
    }
  }
}

@Test func weakFloorPictureNeverCommitsAnEarlyLandingOrARecoveryTranslation() async throws {
  try await weakFloor(DroneExplorer())
}

private func weakFloor(_ explorer: isolated DroneExplorer) throws {
  let w = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: w.spinScan(rgb: false, extended: true), space: w.space, profile: SimulatedWorld.profile,
    resume: nil)
  let body = SimulatedWorld.pose(at: Point(0, 1.232, 0), yaw: 0)
  for i in 0...315 {
    let t = Double(i) / 10
    let weak = i >= 260 && i < 300
    let pose = PoseEstimate(
      time: t, state: .locked, body: body, camera: body, velocity: .zero,
      error: 0.02, confidence: weak ? 0.68 : 0.92)
    let telemetry = Telemetry(
      receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 94,
      velocity: .zero, gimbalPitch: i < 260 ? 0 : -0.7)
    let wish = explorer.wish(pose: pose, telemetry: telemetry, now: t)
    if weak { #expect(wish.phase == .hover && wish.turn == 0 && wish.velocity == .zero) }
    if i > 300 { #expect(wish.phase == .hover && wish.velocity == .zero) }
  }
  let timeouts = explorer.padTimeouts
  #expect(timeouts == 0)
}

@Test func finalBaselineStaysOverThePadIfTheWayBackCloses() {
  let p = Point(0, 1.26, 0)
  var pass = PadPass()
  _ = pass.start(at: 0, position: p, home: p, yaw: 0, final: true)
  let left = pass.destination(at: 4, position: p, home: p)
  let right = pass.destination(at: 6, position: left, home: p)
  #expect((left - p).length < 0.1 && (right - p).length < 0.1)
  #expect((left - right).length > 0.15)
  #expect(pass.destination(at: 8, position: p + Point(0, 0, 0.12), home: p) == p)
}

@Test func secondStationPreservesTheLevelApproachThatEstablishedLock() {
  let goal = Point(-0.64, 1.26, 0.96)
  let approach = PassCamera.view(goal: goal, travelling: true, pitch: -0.48)
  let station = PassCamera.view(goal: goal, travelling: false, pitch: -0.48)
  #expect(approach.pitch == 0 && station.pitch == -0.48)
  #expect(approach.pass != station.pass)
}

@Test func stalledReturnCanPhotographFourNewSectorsOnlyWithAProvedWayHome() {
  var looks = ReturnLooks()
  let w = SimulatedWorld()
  let home = Point(0, 1.26, 0)
  let p = home + Point(0.35, 0, 0)
  let box = Point(repeating: 0.24)
  var map = Volume(space: w.space, launch: w.launch.position)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  var pose = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body, velocity: .zero,
    error: 0.02, confidence: 0.9)
  func allowed(_ extra: Double = 110) -> Bool {
    looks.take(pose: pose, now: 1, home: home, map: map, box: box, spare: extra)
  }
  #expect(!allowed())
  for x: Int32 in -4...5 {
    for z: Int32 in -4...4 {
      for y: Int32 in 2...14 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(!allowed(80))
  #expect(!allowed(.nan))
  pose.confidence = 0.7
  #expect(!allowed())
  pose.confidence = 0.9
  for _ in 0..<4 { #expect(allowed()) }
  #expect(!allowed())
}
