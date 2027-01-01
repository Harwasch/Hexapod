import DroneKit
import Testing

@testable import DroneExplore
@testable import DroneSimulated
@testable import Sortie

private func confirmed(_ site: Site, area: AreaProposal) throws -> Mission {
  let target = try #require(area.confirmedByPersonPress(shown: area, at: 0))
  return Mission(
    scan: [target], mayFly: [target], launches: [site.world.launch.position],
    heightLimit: site.world.space.ceiling)
}

@Test func roomCountsOnlyWitnessesInsideTheOriginalOutline() throws {
  let site = try Site("homes", seed: 1)
  var whole = Footprint(site.world)
  let mission = try confirmed(site, area: site.startingRoom)
  let score = RoomCoverage(whole, site: site, mission: mission)
  var room = try #require(score)
  let door = try #require(site.world.doorway)
  let poses = RoomCoverage.flood(site.world, permission: mission)
  #expect(!poses.isEmpty && poses.allSatisfy { $0.z > door.z })
  let initial = room.score
  #expect(initial.outline == mission.scan[0].outline)
  #expect(initial.cells < whole.total && initial.homeShare > 0.5 && initial.homeShare < 0.75)
  #expect(0 < initial.closeCeiling && initial.closeCeiling <= initial.coarseCeiling)
  #expect(initial.coarseCeiling <= initial.visible && initial.visible <= 1)
  for z in [door.z - 2, 0] {
    for x in [-0.4, 0.4] {
      let camera = SimulatedWorld.pose(at: [x, 1.3, z], yaw: 0, pitch: -1.48)
      let frame = Exposure(
        time: 1, body: camera, camera: camera, velocity: .zero, world: site.world)
      whole.observe(frame)
      room.observe(frame)
    }
    #expect(whole.close > 0)
    if z != 0 { #expect(room.score.coarse == 0) }
  }
  #expect(room.score.close > 0 && room.score.close <= room.score.coarse)
  #expect(room.score.cells == initial.cells)
}

@Test func wholeLotStillReportsThePhysicalStartRoom() throws {
  let site = try Site("homes", seed: 5)
  let mission = try confirmed(site, area: site.lot)
  let room = RoomCoverage(Footprint(site.world), site: site, mission: mission)
  let result = try #require(room?.score)
  #expect(result.scope == "start room in confirmed home")
  #expect(result.cells < result.homeCells)
  #expect(result.outline == site.startingRoom.outline)
}

@Test func hoverEvidenceSeparatesHitsFromBandsAndIgnoresRejectedDepth() throws {
  let site = try Site("home")
  let launch = site.world.launch
  let scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: launch)
  let history = try HoverHistory(scan, space: site.world.space)
  var survey = Survey(volume: Volume(space: site.world.space, launch: launch.position))
  let camera = SimulatedWorld.pose(at: [0.08, 1.04, 0.08], yaw: 0)
  var view = DepthView(
    time: 1, width: 1, height: 1, metres: [1], lens: SimulatedWorld.lens,
    camera: camera, relativeError: 0.01)
  view.positionBound = 0.24
  survey.observe(view)
  history.accepted(view, map: survey.volume)
  let p = P(0.08, 1.04, -0.8)
  let h = P(0.04, 0.04, 0.14)
  let d = survey.volume.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 0.001)
  let probe = Sweep(unit: [0, 1, 0], half: h, limit: 0.001, proved: d)
  #expect(d == 0)
  view.time = 2
  view.metres = [0.8]
  history.accepted(view, map: survey.volume)
  let audit = HoverClosure(p, probe, map: survey.volume, history: history)
  #expect(audit.cells["hit"] == [SIMD3<Int32>(0, 6, -6)])
  #expect(audit.cells["uncertainty band"] == [SIMD3<Int32>(0, 6, -5)])
  for _ in 0..<3 { survey.volume.mark(Key(0, 6, -5), solid: false) }
  let changed = HoverClosure(p, probe, map: survey.volume, history: history)
  #expect(changed.cells["uncertainty band"] == nil)
}

@Test func hoverDiagnosisRequiresAZeroProbeAtThisPosition() throws {
  let site = try Site("home")
  let map = Volume(space: site.world.space, launch: site.world.launch.position)
  let tap = Recorder(map)
  let p = P(0, 1, 0)
  func failed() -> Bool { tap.calls.withLock { $0.zeroHover(at: p) != nil } }
  #expect(!failed())
  let half = P(repeating: 0.2)
  _ = tap.freeTravel(from: p, along: [1, 0, 0], halfExtents: half, limit: 0.001)
  _ = tap.freeTravel(from: p, along: [0, 1, 0], halfExtents: half, limit: 0.2)
  _ = tap.freeTravel(from: p + 1, along: [0, 1, 0], halfExtents: half, limit: 0.001)
  #expect(!failed())
  _ = tap.freeTravel(from: p, along: [0, 1, 0], halfExtents: half, limit: 0.001)
  #expect(failed())
}
