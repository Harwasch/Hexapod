import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func permissionsAndLowestCeiling() async throws {
  let world = SimulatedWorld()
  let p = AreaProposal(
    id: "scan", name: "space", source: .spin, outline: world.space.outline, error: 0.1)
  let area = try #require(p.confirmedByPersonPress(shown: p, at: 1))
  let block = AreaProposal(
    id: "strip", name: "wire", source: .drawn,
    outline: [.init(0.7, -1), .init(1, -1), .init(1, 1), .init(0.7, 1)], error: 0.1)
  let avoid = try #require(block.confirmedByPersonPress(shown: block, at: 2))
  let e = DroneExplorer()
  let invalid = Mission(scan: [Area(p)], mayFly: [area], heightLimit: 2)
  await #expect(throws: DroneFailure.self) {
    try await e.configure(mission: invalid, aircraftCeiling: 3, legalCeiling: 2)
  }
  let m = Mission(
    scan: [area], mayFly: [area], avoid: [avoid], launches: [world.launch.position],
    heightLimit: 2.4)
  try await e.configure(mission: m, aircraftCeiling: 2.2, legalCeiling: 2)
  try await e.begin(
    scan: world.spinScan(), space: world.space, profile: SimulatedWorld.profile,
    resume: nil)
  let map = await e.freeSpace()
  #expect(map.ceiling == 2)
  let d = map.freeTravel(
    from: .init(0, 1, 0), along: .init(1, 0, 0), halfExtents: .zero, limit: 1.5)
  #expect(d > 0 && d <= 0.6)
  await #expect(throws: DroneFailure.self) {
    try await e.configure(mission: m, aircraftCeiling: 3, legalCeiling: 3)
  }
}

@Test func stageOnlyWithinSightAndReserve() throws {
  let p = AreaProposal(
    id: "site", name: "site", source: .walked,
    outline: [.init(-6, -3), .init(6, -3), .init(6, 3), .init(-6, 3)], error: 0.1)
  let a = try #require(p.confirmedByPersonPress(shown: p, at: 0))
  let m = Mission(
    scan: [a], mayFly: [a], launches: [.init(-4, 0, 0), .init(4, 0, 0)], heightLimit: 5)
  let profile = SimulatedWorld.profile
  let plan = try LaunchPlan(mission: m, profile: profile, sightRadius: 3.5) { _, end in end.z < 1 }
  #expect(Set(plan.batteries.map(\.launch)).count == 2)
  #expect(!plan.unserved.isEmpty)
  for section in plan.batteries {
    #expect(section.seconds <= profile.flightSeconds * 0.8)
    #expect(section.stations.allSatisfy { $0.z < 1 })
  }
}

@Test func fineReturnRetainsBoxAndChecksEverySegment() {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: .zero)
  let a = Point(-1, 1, 0.08)
  let b = Point(1, 1, 0.08)
  let box = Point(0.36, 0.23, 0.36)
  for x: Int32 in -10...10 {
    for z: Int32 in -2...2 {
      for y: Int32 in 3...10 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let path = map.fineReturn(from: a, to: b, box: box)
  #expect(path.last == b)
  for (u, v) in zip([a] + path, path) { #expect(map.clear(u, v, box)) }
  map.mark(Key(0, 6, 0), solid: true)
  let below = map.fineReturn(from: a, to: b, box: box)
  #expect(below.last == b)
  #expect(below.contains { $0.y + box.y < 6 * Key.size })
  for (u, v) in zip([a] + below, below) { #expect(map.clear(u, v, box)) }
  for y: Int32 in 3...10 { map.mark(Key(0, y, 0), solid: true) }
  #expect(map.fineReturn(from: a, to: b, box: box).isEmpty)
}

@Test func alternateLaunchRestoresViewsWithoutOldClearance() async throws {
  let w = SimulatedWorld(site: .factory)
  let b = try w.launching(at: .init(0, 16))
  let site = AreaProposal(
    id: "factory", name: "Factory", source: .plan, outline: w.space.outline, error: 0.2)
  let a = try #require(site.confirmedByPersonPress(shown: site, at: 0))
  let m = Mission(
    scan: [a], mayFly: [a], launches: [w.launch.position, b.launch.position], heightLimit: 5)
  let e = DroneExplorer()
  try await e.configure(mission: m, aircraftCeiling: 6, legalCeiling: 8)
  try await e.begin(
    scan: w.spinScan(rgb: false, extended: true), space: w.space, profile: SimulatedWorld.profile,
    resume: nil)
  for i in 1...2 {
    await e.observe(
      w.depth(
        camera: SimulatedWorld.pose(at: Point(Double(i), 1.2, 0), yaw: 0, pitch: -1.3),
        time: Double(i)))
  }
  let progress = await e.progress()
  #expect(progress.coverage > 0)
  let checkpoint = try await e.saved()
  try await e.begin(
    scan: b.spinScan(rgb: false, extended: true), space: b.space, profile: SimulatedWorld.profile,
    resume: checkpoint)
  #expect(await e.progress().coverage == progress.coverage)
  let old = await e.freeSpace().freeTravel(
    from: Point(0, 1, 0), along: Point(1, 0, 0), halfExtents: .zero, limit: 1)
  #expect(old == 0)
}

@Test func missionDiscoveryOmitsUnknownAndReportsIntervals() async throws {
  let e = DroneExplorer()
  #expect(await e.missionMap().cells.isEmpty)
  let world = SimulatedWorld()
  try await e.begin(
    scan: world.spinScan(), space: world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = await e.missionMap()
  #expect(map.step == 0.32)
  #expect(map.cells.contains { $0.x == 0 && $0.z == 0 && $0.lower < 1.26 && $0.upper > 1.26 })
  #expect(!map.cells.contains { $0.x == 20 })
}

@Test func protectViewsBackThroughAChokePoint() {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: .zero)
  let home = Point(0, 1.26, 1.5)
  let far = Point(0, 1.26, -1.5)
  let sideways = Point(2, 1.26, -1.5)
  let gap = Key(Point(0, 1.26, 0)).column
  map.precision[gap] = .init(capture: 0, relative: 0.025, scatter: 0)
  #expect(map.canSeePassage(from: sideways, through: .init(0, 1.26, 0), home: home))
  for sign in [-1.0, 1.0] { map.mark(Key(Point(sign * 0.73, 1.26, 0)), solid: true) }
  #expect(map.canSeePassage(from: far, through: .init(0, 1.26, 0), home: home))
  #expect(!map.canSeePassage(from: sideways, through: .init(0, 1.26, 0), home: home))
  #expect(map.canSeePassage(from: home, through: .init(0, 1.26, 0), home: home))
  map.rangeError = 0.001
  map.precision[gap] = nil
  #expect(!map.canSeePassage(from: sideways, through: .init(0, 1.26, 0), home: home))
  map.rangeError = 0.10
  map.precision[gap] = .init(capture: 0, relative: 0.01, scatter: 0)
  #expect(map.canSeePassage(from: sideways, through: .init(0, 1.26, 0), home: home))
}

@Test func scopeChangesKeepTheHistoryButRecomputeTheShare() throws {
  let world = SimulatedWorld()
  var survey = Survey(volume: Volume(space: world.space, launch: world.launch.position))
  let left = Key(Point(-1, 1, 0))
  let right = Key(Point(1, 1, 0))
  survey.sightings = [
    left: Sight(direction: .init(1, 0, 0), covered: true),
    right: Sight(direction: .init(1, 0, 0)),
  ]
  let proposal = AreaProposal(
    id: "east", name: "East", source: .plan,
    outline: [.init(0, -2), .init(2, -2), .init(2, 2), .init(0, 2)], error: 0)
  let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 1))
  survey.volume.mission = Mission(scan: [area], mayFly: [area], heightLimit: 4)
  survey.recount()
  #expect(survey.coverage == 0)
  survey.volume.mission = nil
  survey.recount()
  #expect(survey.coverage == 0.5)
}

@Test func distantReturnFindsDetourBeforeExhaustingLocalSearch() {
  let w = SimulatedWorld(site: .factory)
  let a = Point(-8, 1.26, 0)
  let b = Point(8, 1.26, 0)
  let box = Point(0.37, 0.23, 0.37)
  var map = Volume(space: w.space, launch: b)
  for x: Int32 in -55...55 {
    for z: Int32 in -22...22 {
      for y: Int32 in 1...21 {
        map.mark(Key(x, y, z), solid: x == 0 && z < 5)
      }
    }
  }
  #expect(!map.clear(a, b, box))
  let path = map.fineReturn(from: a, to: b, box: box)
  #expect(path.last == b)
  for (u, v) in zip([a] + path, path) { #expect(map.clear(u, v, box)) }
}

@Test func completedParcelRemainsAFence() async throws {
  let w = SimulatedWorld()
  let p = AreaProposal(
    id: "parcel", name: "Parcel", source: .parcel,
    outline: [.init(-1, -1), .init(1, -1), .init(1, 1), .init(-1, 1)], error: 0.1)
  let m = AreaProposal(
    id: "site", name: "Site", source: .walked, outline: w.space.outline, error: 0.1)
  let parcel = try #require(p.confirmedByPersonPress(shown: p, at: 1))
  let site = try #require(m.confirmedByPersonPress(shown: m, at: 1))
  let e = DroneExplorer()
  let initial = Mission(scan: [parcel, site], mayFly: [site], heightLimit: 3)
  try await e.configure(mission: initial, aircraftCeiling: 4, legalCeiling: 4)
  try await e.begin(
    scan: w.spinScan(rgb: false), space: w.space, profile: SimulatedWorld.profile, resume: nil)
  let next = Mission(scan: [site], mayFly: [site], heightLimit: 3)
  try await e.configure(mission: next, aircraftCeiling: 4, legalCeiling: 4)
  let travel = await e.freeSpace().freeTravel(
    from: .init(0, 1.25, 0), along: .init(1, 0, 0), halfExtents: .zero, limit: 1.4)
  #expect(travel > 0 && travel < 0.9)
}

@Test func fadingLockLooksBackBeforeReturningAndNeverDrivesWeak() async throws {
  try await checkFadingLockLooksBackBeforeReturningAndNeverDrivesWeak(DroneExplorer())
}

private func checkFadingLockLooksBackBeforeReturningAndNeverDrivesWeak(
  _ explorer: isolated DroneExplorer
) throws {
  let world = SimulatedWorld()
  try explorer.begin(
    scan: world.spinScan(rgb: false), space: world.space, profile: SimulatedWorld.profile,
    resume: nil)
  let body = SimulatedWorld.pose(at: .init(0.65, 1.26, 0), yaw: 0)
  for time in [1.0, 1.5, 2, 2.6, 2.7, 2.8, 2.9, 3] {
    // The return may start before the drone can see the leg. A
    // registered range and two quiet readings must precede translation.
    let optical = time > 2.6 && time < 3
      ? observeLeg(explorer, at: body.position, time: time, to: [0, 1.26, 0]) : nil
    let pose = PoseEstimate(
      time: time, state: time == 3 ? .weak : .locked, body: body, camera: optical,
      velocity: .zero, error: 0.02, confidence: optical == nil ? 0.7 : 0.9)
    let telemetry = Telemetry(
      receivedAt: time, flight: .flying, motorsOn: true, batteryPercent: 90,
      height: body.position.y - world.launch.position.y, velocity: .zero)
    let wish = explorer.wish(pose: pose, telemetry: telemetry, now: time)
    if time < 2.5 {
      #expect(wish.phase == .turn && wish.velocity == .zero && wish.turn < 0)
    } else if time == 2.6 {
      #expect(wish.phase == .goHome && wish.velocity == .zero)
    } else if time == 2.7 {
      #expect(wish.velocity == .zero)
    } else if time < 3 {
      #expect(wish.phase == .goHome && wish.velocity.x < 0)
      #expect(RangeSpeed.commands.contains { abs($0 - wish.velocity.length) < 1e-9 })
    } else {
      #expect(wish.phase == .hover && wish.velocity == .zero)
    }
  }
}
