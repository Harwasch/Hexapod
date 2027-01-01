import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func refinementPagingAndCorruption() throws {
  var t = Tiles()
  t.capacity = 1
  let k = Key(-200, 0, 0)
  for x: Int32 in 0..<4 {
    for y: Int32 in 0..<4 {
      for z: Int32 in 0..<4 { t.vote(k + Key(x, y, z), solid: false) }
    }
  }
  let snapshot = t
  t.vote(k, solid: true)
  #expect(snapshot[k] == 1 && t[k] < 0)
  let neighbour = k + Key(1, 0, 0)
  t.vote(Key(0, 0, 0), solid: false)
  t.focus(near: .zero)
  #expect(t[neighbour] == 1)
  try Data([0]).write(to: #require(t.files.first))
  #expect(t[neighbour] < 0)
  for _ in 0..<10 { t.vote(neighbour, solid: false) }
  #expect(t[neighbour] < 0)
}

@Test func skyNeverVotesAndIndependentRangesNeedBaseline() {
  let w = DroneSimulated.SimulatedWorld()
  let p = SIMD3<Double>(0, 1, 0)
  var d = DepthView(
    time: 1, width: 33, height: 19, metres: .init(repeating: 0, count: 33 * 19), lens: SimulatedWorld.lens,
    camera: .init(position: p, rotation: .init(0, 0, 0, 1)), relativeError: 0.02)
  d.positionBound = 0
  var s = Survey(volume: Volume(space: w.space, launch: .zero))
  let k = Key(Point(0, 1, -1))
  s.observe(d)
  #expect(s.volume.state(k) == .unknown)
  for t in 2...6 {
    d.time = Double(t)
    d.clearRanges = .init(metres: .init(repeating: 12, count: 33 * 19),
      confidence: .init(repeating: t == 2 ? .nan : 1, count: 33 * 19))
    s.observe(d)
  }
  #expect(s.volume.state(k) == .unknown)
  d.time = 7
  d.camera.position.z += 0.4
  s.observe(d)
  #expect(s.volume.state(k) == .unknown)
  d.time = 7.5
  d.camera.position.x += 0.32
  s.observe(d)
  #expect(s.volume.state(k) == .free)
  #expect(s.volume.state(Key(Point(0, 1, -7))) == .unknown)
  #expect(s.volume.speedLimit(at: p, along: Point(0, 0, -1)) < 0.5)
  d.poles = [.init(-5, 0), .init(5, 0)]
  d.time = 8
  s.observe(d)
  #expect(!s.volume.permitted(p, p, .zero))
}

@Test func freshLandingRejectsStepSlopeAndOldFrames() {
  let world = SimulatedWorld()
  let p = Point(0, 1.26, 0)
  var s = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  for frame in world.spinScan().withClearShaft().keyframes { s.observe(frame.depth, spin: true) }
  let box = Point(repeating: 0.32)
  #expect(s.volume.landingShaft(at: p, halfExtents: box) == .unknown)
  var d = world.depth(camera: SimulatedWorld.pose(at: p, yaw: 0, pitch: -.pi / 2), time: 1)
  s.observe(d)
  guard case .clear(_, let seen) = s.volume.landingShaft(at: p, halfExtents: box) else {
    Issue.record("flat support refused")
    return
  }
  #expect(seen == 1)
  let old = d
  d.time = 2
  for y in 0..<d.height {
    for x in 0..<d.width { d.metres[y * d.width + x] -= Float(x) * 0.006 }
  }
  s.observe(d)
  s.observe(old)
  #expect((s.volume.ground(at: .zero)?.slope ?? 0) > 0.14)
  #expect(s.volume.landingShaft(at: p, halfExtents: box) != .clear(surfaceHeight: 0, seenAt: 1))
}

@Test func arrivingPlatformCannotReplaceKnownGround() {
  let w = SimulatedWorld()
  var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  let p = Point(0, 1.26, 0)
  let h = Point(repeating: 0.32)
  for f in w.spinScan().keyframes { s.observe(f.depth, spin: true) }
  var d = w.depth(camera: SimulatedWorld.pose(at: p, yaw: 0, pitch: -.pi / 2), time: 2)
  d.metres = .init(repeating: 0.82, count: d.metres.count)
  s.observe(d)
  if case .clear = s.volume.landingShaft(at: p, halfExtents: h) {
    Issue.record("an elevated platform cannot replace measured support")
  }
}

@Test func fineSweepMatchesEveryVoxelOfEachPrism() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  for x: Int32 in -10...10 {
    for z: Int32 in -10...10 {
      for y: Int32 in 2...14 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let a = Point(-0.8, 0.82, 0.96)
  let b = Point(0.92, 1.78, -0.8)
  let h = Point(0.22, 0.2, 0.2)
  #expect(map.clear(a, b, h))
  for i in 0...100 {
    var obstacle = map
    let p = a + (b - a) * (Double(i) / 100)
    obstacle.mark(Key(p + Point(0.22, 0.2, -0.2)), solid: true)
    #expect(!obstacle.clear(a, b, h))
    #expect(!obstacle.clear(b, a, h))
  }
}

@Test func fullClimbRequiresProofInEverySite() async throws {
  for site in SimulatedWorld.Site.allCases {
    let world = SimulatedWorld(site: site)
    let e = DroneExplorer()
    let scan = world.spinScan(rgb: false, extended: true)
    for positiveControl in [false, true] {
      try await e.begin(
        scan: positiveControl ? scan.withClearShaft() : scan, space: world.space,
        profile: SimulatedWorld.profile, resume: nil)
      let d = await e.freeSpace().freeTravel(
        from: world.launch.position, along: Point(0, 1, 0),
        halfExtents: .init(0.318, 0.18, 0.318), limit: 1.32)
      #expect((d == 1.32) == positiveControl, "launch sweep in \(site)")
    }
  }
}

@Test func descendingStillRefreshesGuardEvidenceAfterOrdinaryLand() async throws {
  try await checkDescendingStillRefreshesGuardEvidenceAfterOrdinaryLand(DroneExplorer())
}

private func checkDescendingStillRefreshesGuardEvidenceAfterOrdinaryLand(
  _ explorer: isolated DroneExplorer
) throws {
  let world = SimulatedWorld()
  try explorer.begin(
    scan: world.spinScan().withClearShaft(), space: world.space, profile: SimulatedWorld.profile, resume: nil)
  let p = Point(0, 1.26, 0)
  let camera = SimulatedWorld.pose(at: p, yaw: 0, pitch: -.pi / 2)
  for i in 0...12 {
    let t = Double(i) * 0.25
    let pose = PoseEstimate(
      time: t, state: .locked, body: SimulatedWorld.pose(at: p, yaw: 0),
      camera: camera, error: 0.02, confidence: 0.95)
    let telemetry = Telemetry(
      receivedAt: t, flight: i == 1 ? .landing : .flying, motorsOn: true, batteryPercent: 90)
    explorer.observe(world.depth(camera: camera, time: t))
    let wish = explorer.wish(pose: pose, telemetry: telemetry, now: t)
    if i > 0 { #expect(wish.phase == .land) }
  }
  let map = explorer.freeSpace()
  guard case .clear(_, let seen) = map.landingShaft(at: p, halfExtents: .init(repeating: 0.32))
  else {
    Issue.record("fresh support missing")
    return
  }
  #expect(seen == 3)
}

@Test func slopedGroundIsLocalAndStillBlocksFurniture() {
  let w = SimulatedWorld(site: .property)
  var map = Volume(space: w.space, launch: w.launch.position)
  let p = Point(0, 1.26, 0)
  let box = Point(repeating: 0.32)
  for x: Int32 in -3...3 {
    for z: Int32 in -3...3 {
      let col = Key(x, 0, z)
      map.terrain[col] = w.groundHeight(x: col.centre.x)
      // The upper uncertainty band covers the next voxel on the uphill side.
      map.mark(Key(x, x >= 0 ? 1 : 0, z), solid: true)
      for y: Int32 in 2...12 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(map.fits(p, box))
  map.mark(Key(Point(0, 0.46, 0)), solid: true)
  #expect(!map.fits(p, box))
}

@Test func cachedStationsAgreeWithCompleteBodyAndDescentChecks() {
  let world = SimulatedWorld(site: .property)
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  for frame in world.spinScan(rgb: false, extended: true).withClearShaft().keyframes {
    survey.observe(frame.depth, spin: true)
  }
  survey.volume.mark(Key(Point(0.7, 0.45, 0.55)), solid: true)
  let map = survey.volume
  var index = StationIndex(map)
  let h = Point(0.37, 0.23, 0.37)
  var valid = 0
  for x in -8...8 {
    for z in -8...8 {
      for y in 0...15 {
        let p = Point(Double(x) * 0.32, Double(y) * 0.32, Double(z) * 0.32)
        let full = map.fits(p, h)
        if full { valid += 1 }
        #expect(full == index.fits(p, h))
      }
    }
  }
  #expect(valid > 0)
}

@Test func lostPageInvalidatesLaunchSupport() {
  let w = SimulatedWorld()
  var s = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  for frame in w.spinScan(rgb: false).withClearShaft().keyframes { s.observe(frame.depth, spin: true) }
  let origin = w.launch.position
  let half = Point(0.32, 0.18, 0.32)
  let h = Point(0, 1, 0)
  #expect(s.volume.freeTravel(from: origin, along: h, halfExtents: half, limit: 1.32) == 1.32)
  s.volume.evidence.close(Key(Point(0, -0.05, 0)).tile)
  #expect(s.volume.freeTravel(from: origin, along: h, halfExtents: half, limit: 1.32) == 0)
}

@Test func padObservationMustSpanTheActualGuardFootprint() throws {
  let world = SimulatedWorld(home: 0, seed: 9)
  let profile = SimulatedWorld.profile
  let p = Point(0, 1.26, 0)
  let camera = SimulatedWorld.pose(at: p, yaw: 0, pitch: profile.gimbalRange.lowerBound)
  let fix = PoseEstimate(
    time: 2, state: .locked, body: camera, camera: camera,
    velocity: .zero, error: 0.02, confidence: 0.94)
  let half =
    profile.halfExtents.length + 0.08
    + fix.sweepBound(age: 0.1, speed: 0, braking: 1.2, wind: profile.wind)
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let scan = world.spinScan(rgb: false, extended: true)
  for frame in scan.keyframes { survey.observe(frame.depth, spin: true) }
  try survey.volume.mesh(scan)
  let h = Point(repeating: half)
  survey.observe(world.depth(camera: camera, time: 2))
  if case .clear = survey.volume.landingShaft(at: p, halfExtents: h) {
    Issue.record("The short edge cannot see the full stationary landing footprint")
  }
  let higher = Point(0, 1.76, 0)
  for i in 3...6 {
    let view = SimulatedWorld.pose(
      at: higher, yaw: Double(i) * .pi / 2,
      pitch: profile.gimbalRange.lowerBound)
    survey.observe(world.depth(camera: view, time: Double(i) * 0.1 + 2))
  }
  // The opposite side can now be seen, but a step always vetoes descent.
  let edge = Key(Point(0.65, 0.32, 0))
  survey.volume.mark(edge, solid: true)
  if case .clear = survey.volume.landingShaft(at: higher, halfExtents: h) {
    Issue.record("Landing through an obstacle at the edge of the footprint")
  }
}
