import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func observation(_ x: Double, _ time: Double, _ error: Double?) -> DepthView {
  var depth = DepthView(
    time: time, width: 1, height: 1, metres: [0],
    lens: SimulatedWorld.lens, camera: SimulatedWorld.pose(at: .init(x, 1.4, 0), yaw: 0),
    relativeError: 0)
  depth.positionBound = error
  depth.clearRanges = ClearRanges(metres: [4], confidence: [0.95])
  return depth
}

@Test func surveyEvidenceNeedsTwoDifferentOriginsAndCaptureError() {
  let world = SimulatedWorld(site: .factory)
  let p = Point(0.25, 1.4, -3)
  for bound: Double? in [0.04, nil, .nan, 1.1] {
    var map = Survey(volume: Volume(space: world.space, launch: world.launch.position))
    map.volume.atlas = SurveyGrid(world.space)
    map.observe(observation(-0.25, 0, bound))
    var empty = observation(1, 1, bound)
    empty.clearRanges?.metres[0] = .nan
    map.observe(empty)
    map.observe(observation(-0.25, 2, bound))
    map.observe(observation(0.25, 1, bound))
    #expect(map.volume.atlas?.covers(p, p) == false)
    map.observe(observation(0.25, 3, bound))
    #expect(map.volume.atlas?.covers(p, p) == (bound == 0.04))
    var hit = observation(0.25, 4, 0)
    hit.clearRanges = nil
    hit.metres = [3]
    map.observe(hit)
    #expect(map.volume.atlas?.covers(p, p) == false)
  }
}

@Test func gpsNeedsEarlierEvidenceAndContinuousClearance() {
  let w = SimulatedWorld(site: .factory)
  var grid = SurveyGrid(w.space)
  for x in -12...24 {
    for z in -12...12 {
      grid.columns[SurveyGrid.id(x, z)] = SurveyGrid.Column(open: 0xffff)
    }
  }
  grid.time = 3
  var map = Volume(space: w.space, launch: w.launch.position)
  map.atlas = grid
  let p = Point(0, 2, 0)
  let q = Point(2, 2, 0)
  let h = Point(repeating: 1.7)
  #expect(!map.preservesClearance(from: p, to: q, halfExtents: h, provedBy: 2))
  #expect(map.preservesClearance(from: p, to: q, halfExtents: h, provedBy: 3))
  #expect(!map.preservesClearance(from: p, to: q - Point(0, 0.1, 0), halfExtents: h, provedBy: 3))
  map.atlas?.columns[SurveyGrid.id(10, 0)]?.blocked = 1 << 6
  #expect(!map.preservesClearance(from: p, to: q, halfExtents: h, provedBy: 3))
}

@Test func wideBeforeDetailAndFreshnessAcrossBattery() throws {
  let w = SimulatedWorld(site: .factory)
  let p = AreaProposal(
    id: "test", name: "site", source: .plan, outline: w.space.outline, error: 0.1)
  let a = try #require(p.confirmedByPersonPress(shown: p, at: 1))
  let m = Mission(scan: [a], mayFly: [a], detail: .fine, heightLimit: 6)
  #expect(m.usesStrips)
  var pass = WidePass(mission: m, home: .init(0, 1.2, 0), ceiling: 6)
  pass.choose(from: pass.home, speed: 1)
  #expect(!pass.near)
  #expect(pass.lanes.count == 2)
  #expect(abs(pass.lanes.first!.y) < 0.01)
  let near = try #require(pass.strips.first { $0.near })
  pass.lanes = []
  pass.strips = [near]
  pass.choose(from: pass.home, speed: 1)
  #expect(pass.near)
  #expect(pass.closeHeight < pass.desiredHeight)
  let strip = Strip(start: .init(0, 0), end: .init(10, 0), width: 2, near: false, area: 0)
  var seen = Detail()
  let before = strip.value(from: pass.home, observed: seen, speed: 1)
  for i in 0...10 {
    for k in -1...0 {
      seen.overview[.init(i, k)] = Sight(direction: .init(0, -1, 0), covered: true)
    }
  }
  #expect(before.score > 0)
  #expect(strip.value(from: pass.home, observed: seen, speed: 1).score == 0)
  #expect(
    strip.value(from: .init(12, 1, 0), observed: Detail(), speed: 1).waypoints.first == strip.end)
}

@Test func slopeAtTheEdgeOfTheLiftIsNotAStep() throws {
  let w = SimulatedWorld(site: .property, seed: 2)
  let scan = w.spinScan(rgb: false, extended: true)
  var map = Survey(volume: Volume(space: w.space, launch: w.launch.position))
  for frame in scan.keyframes { map.observe(frame.depth, spin: true) }
  try map.volume.mesh(scan)
  let h = Point(0.668, 0.53, 0.668)
  let p = w.launch.position
  let up = Point(0, 1, 0)
  #expect(map.volume.freeTravel(from: p, along: up, halfExtents: h, limit: 1.32) == 1.32)
  var obstacle = scan
  obstacle.vertices.append(.init(0.64, 0.10, 0))
  try map.volume.mesh(obstacle)
  #expect(map.volume.freeTravel(from: p, along: up, halfExtents: h, limit: 1.32) == 0)
}

@Test func reLockKeepsTheRecoveredBearingInsteadOfUndoingTheTurn() throws {
  let w = SimulatedWorld(site: .property)
  let p = AreaProposal(
    id: "site", name: "Site", source: .plan, outline: w.space.outline, error: 0.1)
  let area = try #require(p.confirmedByPersonPress(shown: p, at: 1))
  let mission = Mission(scan: [area], mayFly: [area], detail: .overview, heightLimit: 12)
  let start = Point(0, 2, 0)
  let map = Volume(space: w.space, launch: w.launch.position)
  var pass = WidePass(mission: mission, home: start, ceiling: 12)
  pass.lanes = [Flat(0, -10)]
  func step(_ t: Double, yaw: Double, quality: Double, sigma: Double = 0.06) -> FlightWish {
    let pose = SimulatedWorld.pose(at: start, yaw: yaw)
    let fix = PoseEstimate(
      time: t, state: .locked, body: pose, camera: pose, velocity: .zero, error: sigma,
      confidence: quality)
    return pass.wish(
      map: map, profile: SimulatedWorld.profile, body: pose, pose: fix, remaining: 480, now: t)
  }
  _ = step(1, yaw: 0, quality: 0.58)
  let searching = step(2, yaw: 0.35, quality: 0.58)
  #expect(searching.turn > 0)
  #expect(searching.velocity == .zero)
  let broad = step(2.1, yaw: 0.5, quality: 0.73, sigma: 0.08)
  #expect(broad.velocity == .zero)
  #expect(pass.searchingYaw)
  let found = step(2.2, yaw: 0.5, quality: 0.73)
  #expect(found.turn == 0)
  #expect(abs(pass.cameraBias - 0.5) < 1e-6)
  #expect(found.velocity == .zero)  // a landmark alone supplies no depth
}

@Test func stationHeightIncludesTheCaptureUncertaintyOfAcceptedViews() {
  let world = SimulatedWorld(home: 7)
  var map = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  map.observe(observation(0, 2, 0.06))
  map.observe(observation(0, 1, 1.0))
  map.observe(observation(0, 3, .nan))
  map.observe(observation(0, 4, 0.02))
  #expect(map.volume.captureBound == 0.06)
}

@Test func coarseSweepsCannotIgnoreMeshOrLostFinePages() throws {
  let w = SimulatedWorld(site: .factory)
  var map = Volume(space: w.space, launch: w.launch.position)
  var grid = SurveyGrid(w.space)
  for x in -5...12 {
    for z in -5...5 {
      grid.columns[SurveyGrid.id(x, z)] = SurveyGrid.Column(open: 0xffff)
    }
  }
  map.atlas = grid
  let p = Point(0, 2, 0)
  let v = Point(1, 0, 0)
  func travel(_ volume: Volume) -> Double {
    volume.freeTravel(from: p, along: v, halfExtents: .init(repeating: 0.4), limit: 2)
  }
  #expect(travel(map) == 2)
  var lost = map
  lost.evidence.close(Key(p).tile)
  #expect(travel(lost) == 0)
  let obstacle = SpinScan(
    vertices: [.init(1.4, 2, 0)], triangles: [], keyframes: [], launch: w.launch)
  try map.mesh(obstacle)
  #expect(travel(map) < 1.1)
}

@Test func overlappingOuterStripLooksAcrossTheLane() throws {
  let world = SimulatedWorld(site: .factory)
  let p = AreaProposal(
    id: "site", name: "Site", source: .plan, outline: world.space.outline, error: 0.1)
  let area = try #require(p.confirmedByPersonPress(shown: p, at: 1))
  let mission = Mission(scan: [area], mayFly: [area], detail: .overview, heightLimit: 6)
  var pass = WidePass(mission: mission, home: .init(0, 2, 0), ceiling: 6)
  pass.lanes = [.init(-50, -5), .init(50, -5)]
  let body = SimulatedWorld.pose(at: .init(-50, 3.2, -5), yaw: 0)
  let fix = PoseEstimate(time: 1, state: .locked, body: body, error: 0.15, confidence: 0.7)
  let map = Volume(space: world.space, launch: world.launch.position)
  _ = pass.wish(
    map: map, profile: SimulatedWorld.profile, body: body, pose: fix, remaining: 480, now: 1)
  // A structural lock with a 45 cm bound and no mapped air cannot
  // count as arrival. Supply a precise camera fix at the same station.
  #expect(!pass.broadside && pass.lanes.count == 2)
  let local = PoseEstimate(
    time: 1.1, state: .locked, body: body, camera: body, error: 0.03, confidence: 0.9)
  _ = pass.wish(
    map: map, profile: SimulatedWorld.profile, body: body, pose: local, remaining: 479, now: 1.1)
  #expect(pass.broadside && pass.cameraBias < -1)
  #expect(pass.lanes == [.init(50, -5)])
}

@Test func surveyLayerShowsOnlyFullIntervalsAndLosesCoverageOnPageFailure() {
  let w = SimulatedWorld(site: .factory)
  var grid = SurveyGrid(w.space)
  var volume = Volume(space: w.space, launch: w.launch.position)
  // One complete neighbourhood. The installed outline needs one
  // 32 cm ring. The original simulated body needed two.
  let hull = SimulatedWorld.profile.halfExtents
  let ring = Int(ceil((hypot(hull.x, hull.z) + 0.13) / SurveyGrid.cell))
  for x in -ring...ring {
    for z in -ring...ring {
      grid.columns[SurveyGrid.id(x, z)] = SurveyGrid.Column(open: 0x1ff, blocked: 1 << 9)
    }
  }
  var detail = Detail()
  detail.close[.zero] = Sight(direction: Point(0, -1, 0), covered: true)
  let cells = grid.topView(volume: volume, profile: SimulatedWorld.profile, detail: detail).cells
  #expect(cells.count == 1)
  #expect(cells.first?.coverage == 1)
  #expect(cells.first?.roof == true)
  volume.evidence.close(Key(Point(0, 2, 0)).tile)
  #expect(
    grid.topView(volume: volume, profile: SimulatedWorld.profile, detail: detail).cells.isEmpty)
}

@Test func progressKeepsCoarseAndCloseSeparateAfterAnAreaEdit() throws {
  let world = SimulatedWorld(site: .factory)
  let p = AreaProposal(
    id: "site", name: "Site", source: .plan, outline: world.space.outline, error: 0.1)
  let area = try #require(p.confirmedByPersonPress(shown: p, at: 1))
  var detail = Detail()
  let sight = Sight(direction: Point(0, -1, 0), covered: true)
  detail.overview[.zero] = sight
  detail.overview[.init(3, 3)] = sight
  detail.overview[.init(65, 65)] = sight
  detail.close[.zero] = sight
  let wide = Mission(scan: [area], mayFly: [area], detail: .overview, heightLimit: 6)
  let fine = Mission(scan: [area], mayFly: [area], detail: .fine, heightLimit: 6)
  #expect(detail.coverage(in: wide) == 1)
  #expect(detail.coverage(in: fine) == 0.5)
}

@Test func slowApproachKeepsTheActualAgeAndWholeStop() {
  let body = SimulatedWorld.pose(at: Point(0, 1.26, 0), yaw: 0)
  let pose = PoseEstimate(time: 1, state: .locked, body: body, error: 0.02, confidence: 0.9)
  let profile = SimulatedWorld.profile
  let age = 0.10
  let settled = pose.sweepBound(age: age, speed: 0.05, braking: 1.2, wind: profile.wind)
  let cruise = pose.sweepBound(age: 0.16, speed: 0.1, braking: 1.2, wind: profile.wind)
  #expect(settled < cruise)
  let old = pose.sweepBound(age: 0.3, speed: 0.05, braking: 1.2, wind: profile.wind)
  #expect(old > cruise)
  let room = SimulatedWorld()
  var map = Volume(space: room.space, launch: room.launch.position)
  // Include the 85 ms capture delay. The old hull no longer clears
  // this aisle even at 5 cm/s. Check the installed hull independently.
  let bodyRadius = hypot(profile.halfExtents.x, profile.halfExtents.z)
  #expect(hypot(0.14, 0.14) + 0.08 + settled > 0.64)
  #expect(bodyRadius + 0.08 + settled < 0.64)
  #expect(bodyRadius + 0.08 + cruise > 0.64)
  for x: Int32 in -4...3 {
    for z: Int32 in -10...5 {
      for y: Int32 in 4...11 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let p = body.position
  let target = p - Point(0, 0, Routes.spacing)
  let hull = Point(bodyRadius, profile.halfExtents.y, bodyRadius) + 0.08
  #expect(!map.clear(p, target, Point(0.198, 0.06, 0.198) + 0.08 + settled))
  #expect(map.clear(p, target, hull + settled))
  #expect(!map.clear(p, target, hull + cruise))
  #expect(!map.clear(p, target, hull + old))
}

@Test func wideReturnInspectsTheActualPadAndCanResumeWithTimeToSpare() throws {
  let world = SimulatedWorld(site: .property)
  let proposal = AreaProposal(
    id: "lot", name: "Lot", source: .plan, outline: world.space.outline, error: 0.1)
  let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 1))
  let mission = Mission(scan: [area], mayFly: [area], detail: .standard, heightLimit: 12)
  let home = world.launch.position + Point(0, 1.2, 0)
  var pass = WidePass(mission: mission, home: home, ceiling: 12)
  pass.returning = true
  pass.lanes = [.init(0, -12)]
  pass.breadcrumb.append(Point(0, 3, -4))
  #expect(!pass.atPad(home + Point(0.15, 0, 0)))
  #expect(!pass.atPad(home + Point(0, 2, 0)))
  #expect(pass.atPad(home + Point(0, 0.18, 0)))
  let saved = pass.strips.count
  pass.resume(at: home, now: 42)
  #expect(!pass.returning && pass.lanes.isEmpty && pass.strips.count == saved)
  #expect(pass.breadcrumb == [home] && pass.lastMotion == 42 && pass.advanced == 42)
  #expect(pass.countdown >= FlightBudget.touchdown)
}

@Test func directDepthNeedsTwoWholeProjectionsAndCannotSeePastItsHit() {
  let world = SimulatedWorld(site: .property)
  let p = Point(0.1, 1.45, -2)
  func hit(_ origin: Double, _ range: Float) -> DepthView {
    var d = observation(origin, 0, 0.04)
    d.clearRanges = nil
    d.metres = [range]
    d.relativeError = 0.01
    return d
  }
  var grid = SurveyGrid(world.space)
  for _ in 0..<3 { grid.observe(hit(-0.32, 4), spin: true) }
  #expect(!grid.covers(p, p))
  for range: Float in [0, .nan, .infinity] { grid.observe(hit(0.32, range), spin: true) }
  #expect(!grid.covers(p, p))
  grid.observe(hit(0.32, 4), spin: true)
  #expect(grid.covers(p, p))
  #expect(!grid.covers(Point(0, 1.4, -4), Point(0, 1.4, -4)))
  grid.observe(hit(0.1, 2), spin: true)
  #expect(!grid.covers(p, p))
}

@Test func oneLowObservationCannotForgetUnpairedAirAboveThePhone() {
  let w = SimulatedWorld(site: .property)
  var grid = SurveyGrid(w.space)
  let high = Point(0, 2.8, -3)
  func layer(_ x: Double, _ y: Double) -> DepthView {
    var d = observation(x, 0, 0.04)
    d.camera = SimulatedWorld.pose(at: Point(x, y, 0), yaw: 0)
    return d
  }
  grid.observe(layer(-0.45, 2.8), spin: true)
  grid.observe(layer(0, 0.7), spin: true)
  #expect(!grid.covers(high, high))
  grid.observe(layer(0.45, 2.8), spin: true)
  #expect(grid.covers(high, high))
}

@Test func firstStripCollectsParallaxBeforeTurningAwayFromTheLaunchView() throws {
  let w = SimulatedWorld(site: .property)
  let proposal = AreaProposal(
    id: "lot", name: "Lot", source: .plan, outline: w.space.outline, error: 0.1)
  let a = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 1))
  let m = Mission(scan: [a], mayFly: [a], detail: .standard, heightLimit: 12)
  let p = Point(0, 3, 0)
  let camera = SimulatedWorld.pose(at: p, yaw: 0)
  let fix = PoseEstimate(
    time: 1, state: .locked, body: camera, camera: camera, velocity: .zero, error: 0.02,
    confidence: 0.9)
  func start(_ map: Volume) -> FlightWish {
    var pass = WidePass(mission: m, home: p, ceiling: 12)
    pass.lanes = [Flat(6, 4), Flat(6, -16)]
    return pass.wish(
      map: map, profile: SimulatedWorld.profile, body: camera, pose: fix, remaining: 500, now: 1,
      field: LandmarkField())
  }
  var map = Volume(space: w.space, launch: w.launch.position)
  var grid = SurveyGrid(w.space)
  map.atlas = grid
  let refused = start(map)
  #expect(refused.turn == 0 && refused.velocity == .zero)
  for x in -6...6 {
    for z in -6...6 { grid.columns[SurveyGrid.id(x, z)] = .init(open: .max) }
  }
  map.atlas = grid
  let moving = start(map)
  #expect(moving.turn == 0 && moving.velocity.x > 0 && moving.velocity.z == 0)
  #expect(moving.velocity.y == 0 && moving.velocity.length <= 0.25)
}

@Test func tiltedPhoneProjectsTheActualCornersAboveThePad() {
  let w = SimulatedWorld(site: .property)
  var grid = SurveyGrid(w.space)
  let rays = ClearRanges(
    metres: [Float](repeating: 5, count: 5184), confidence: [Float](repeating: 0.95, count: 5184))
  for x in [19.5, 20.5] {
    var view = DepthView(
      time: 0, width: 96, height: 54, metres: [Float](repeating: 0, count: 5184),
      lens: SimulatedWorld.lens,
      camera: SimulatedWorld.pose(at: Point(x, 2.67, 36), yaw: 0, pitch: -0.32),
      relativeError: 0.008)
    view.positionBound = 0.04
    view.clearRanges = rays
    grid.observe(view, spin: true)
  }
  let observed = Point(20, 2.8, 32.5)
  let missing = Point(20, 3.15, 32.5)
  #expect(grid.covers(observed, observed))
  #expect(!grid.covers(missing, missing))
}

@Test func slowMeasuredTravelCountsBeforeThePaceEstimatorHasASample() {
  var samples = MotionEvidence()
  func moved(_ t: Double, _ x: Double, _ bound: Double) -> Bool {
    samples.moved(at: Point(x, 2, 0), bound: bound, picture: t)
  }
  #expect(!moved(0, 0, 0.11))
  #expect(!moved(1, 0.19, 0.10))
  #expect(!moved(0, 0.28, 0.10))
  #expect(moved(2, 0.28, 0.10))
  #expect(!moved(3, 0.55, 0.30))
  #expect(!moved(4, 0.56, .nan))
}

@Test func stalledStripRetainsItsReturnAndTriesAnotherBaselineBeforeGivingUp() throws {
  let world = SimulatedWorld(site: .property)
  let plan = AreaProposal(
    id: "site", name: "Site", source: .plan, outline: world.space.outline, error: 0.1)
  let area = try #require(plan.confirmedByPersonPress(shown: plan, at: 1))
  let mission = Mission(scan: [area], mayFly: [area], detail: .overview, heightLimit: 12)
  let home = Point(0, 2, 0)
  var pass = WidePass(mission: mission, home: home, ceiling: 12)
  pass.lanes = [Flat(5, 0)]
  let pose = SimulatedWorld.pose(at: home, yaw: 0)
  #expect(!pass.retryConnector(body: pose, now: 2, spare: 50))
  #expect(pass.retryConnector(body: pose, now: 2, spare: 220))
  #expect(pass.breadcrumb == [home] && pass.lanes == [Flat(5, 0)] && !pass.returning)
  #expect(abs(pass.cameraBias + .pi / 2) < 1e-6)
  #expect(pass.retryConnector(body: pose, now: 4, spare: 220))
  #expect(!pass.retryConnector(body: pose, now: 6, spare: 220))
  #expect(pass.arrivals == 0)
  pass.resume(at: home, now: 12)
  pass.returning = true
  #expect(!pass.retryConnector(body: pose, now: 15, spare: 220))
}
