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
  #expect(map.fineReturn(from: a, to: b, box: box).isEmpty)
}
