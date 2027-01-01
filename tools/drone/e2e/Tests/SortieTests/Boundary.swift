import DroneExplore
import DroneKit
import DroneMission
import DroneSimulated
import DroneTrack
import Foundation
import Testing

@testable import Sortie

@Test func loopbackOnly() async {
  let socket = Socket()
  await #expect(throws: (any Error).self) { try await socket.open(host: "localhost", port: 9003) }
}

private func parcel(_ x: Double = 0) -> AreaProposal {
  AreaProposal(
    id: "a", name: "Porch", source: .found,
    outline: [[x, 0], [x + 1, 0], [x + 1, 1], [x, 1]], error: 0.05, floor: 0.5, ceiling: 2)
}

@Test func answerBoundToExactPictureQuestionAndBattery() {
  let found = FoundArea(area: parcel(), kind: .room, coverage: 0, batteryPercent: 5)
  let q = MissionQuestion(id: "q", target: found, askedAt: 22)
  let receipt = WebAnswer(leg: 0, questionId: "q", choice: .scan, shown: parcel())
  #expect(receipt.validated(for: q, leg: 0)?.choice == .scan)
  #expect(receipt.validated(for: q, leg: 1) == nil)
  for number in [0.01, 100, Double.nan, Double.infinity] {
    let edited = WebAnswer(leg: 0, questionId: "q", choice: .scan, shown: parcel(number))
    #expect(edited.validated(for: q, leg: 0) == nil)
  }
  let old = WebAnswer(leg: 0, questionId: "old", choice: .scan, shown: parcel())
  #expect(old.validated(for: q, leg: 0) == nil)
}

@Test func hostileAndLateAnswersNeverExtendPermission() throws {
  let lot = try Site("home").lot
  let controls = MissionControls(aircraftCeiling: 12, legalCeiling: 10, tieError: 0)
  var guardrail = FlightGuardCore(
    profile: DroneSimulated.SimulatedWorld.profile, controls: controls)
  let draft = Mission(scan: [Area(lot)], mayFly: [Area(lot)], heightLimit: 3)
  let preview = guardrail.previewMission(draft, at: 1)
  let shown = try #require(preview)
  let confirmed = guardrail.confirmByPersonPress(shown, current: draft, using: controls, at: 2)
  let mission = try #require(confirmed)
  for x in [0.0, 500] {
    var guide = MissionGuide(mission: mission, halfExtents: [0.14, 0.06, 0.14])
    let target = FoundArea(area: parcel(x), kind: .room, coverage: 0, batteryPercent: 3)
    guide.update(phase: .flying, areas: [target], batteryPercent: 50, now: 3)
    guide.observe(.adjacent("a"), now: 4, online: false)
    if x == 0 {
      let q = try #require(guide.question)
      let accepted = guide.personPressed(.init(questionID: q.id, choice: .scan), now: 34)
      #expect(!accepted)
    } else {
      #expect(guide.question == nil)
    }
    #expect(guide.mission == mission)
    #expect(guardrail.mission == mission)
  }
}

@Test(arguments: ["home", "ranch"])
func groundPictureHasAnIndependentVisualLock(name: String) async throws {
  let site = try Site(name)
  let tracker = DroneTracker()
  let spin = site.spin()
  if name == "ranch" { #expect(spin.padSpin.keyframes.count < spin.keyframes.count) }
  try await tracker.begin(scan: spin.padSpin, profile: SimulatedWorld.profile)
  var usable = 0
  var sensor = Sensor()
  var readings = AircraftReadings(world: site.world)
  for i in 0..<18 {
    let time = Double(i) / 10 + 30
    var image = site.world.render(camera: site.world.launch, time: time).picture
    image.luma = sensor.expose(image.luma, channels: 1)
    let t = Telemetry(
      receivedAt: time, flight: .grounded, motorsOn: false, height: 0,
      velocity: .zero, attitude: .zero, gimbalPitch: 0)
    let pose = await tracker.track(image, telemetry: readings.sample(t))
    if pose.usableLock, let body = pose.body {
      #expect((body.position - site.world.launch.position).norm <= pose.positionBound(age: 0))
      usable += 1
    }
  }
  #expect(usable >= 3)
}

@Test func measuredNeighboursKeepUnknownCellsOutAndReturnCostsIn() throws {
  // Two full windows. The map asks about no ground under a square metre.
  let cells = [-2, -1, 0, 1].flatMap { x in
    [0, 1].map { z in
      MissionCell(x: x, z: z, lower: 1, upper: 2, roof: true, coverage: 0, batteryPercent: 7)
    }
  }
  let map = Neighbour(step: 0.5, cells: cells)
  let a = try #require(Neighbour.nearby(map, launch: .zero, leg: 0).first)
  let b = try #require(Neighbour.nearby(map, launch: .zero, leg: 1).first)
  #expect(a.batteryPercent == 28 && b.batteryPercent == 28)
  #expect(a.id != b.id)
  #expect(a.area.outline.allSatisfy { $0.x <= 0 && $0.y <= 1 })
  #expect(b.area.outline.allSatisfy { $0.x >= 0 && $0.y <= 1 })
  #expect(Neighbour.nearby(Neighbour(step: .nan, cells: cells), launch: .zero, leg: 0).isEmpty)
}

@Test(arguments: ["home", "ranch"])
func editedTargetStaysInTheDisplayedParcel(name: String) throws {
  let site = try Site(name)
  #expect(site.covers(site.lot.outline))
  for value in [1e9, -1e9, .nan, .infinity] {
    var outline = site.lot.outline
    outline[2].x = value
    #expect(!site.covers(outline))
  }
}

@Test func measuredPadCoversRisingDriftInsideLaunchRadiusOnly() async throws {
  let site = try Site("home")
  let scan = site.spin()
  let explorer = DroneExplorer()
  try await explorer.begin(
    scan: scan, space: site.world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = await explorer.freeSpace()
  let p = scan.launch.position
  let h = SIMD3(0.32, 0.18, 0.32)
  let direction = SIMD3(0.8, 0.6, 0.0)
  #expect(map.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 1.2) == 1.2)
  #expect(map.freeTravel(from: p, along: direction, halfExtents: h, limit: 0.01) == 0.01)
  #expect(map.freeTravel(from: p, along: direction, halfExtents: h, limit: 0.05) == 0)
  #expect(map.freeTravel(from: p, along: [1, 0, 0], halfExtents: h, limit: 0.01) == 0)
  #expect(map.freeTravel(from: p, along: -direction, halfExtents: h, limit: 0.01) == 0)
}

@Test func wideMissionRetainsMeasuredLocalCells() async throws {
  let site = try Site("ranch")
  let scan = site.spin()
  let explorer = DroneExplorer()
  let now = 1.0
  let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  var core = FlightGuardCore(profile: SimulatedWorld.profile, controls: controls)
  let draft = Mission(
    scan: [Area(site.lot)], mayFly: [Area(site.lot)],
    avoid: site.avoid.map(Area.init), launches: [scan.launch.position], heightLimit: 12)
  let preview = core.previewMission(draft, at: now)
  let shown = try #require(preview)
  let approval = core.confirmByPersonPress(shown, current: draft, using: controls, at: now + 1)
  let mission = try #require(approval)
  try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  try await explorer.begin(
    scan: scan, space: site.world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = await explorer.missionMap()
  #expect(!map.cells.isEmpty)
}

@Test func pendingQuestionNeverDelaysAReturnOrLanding() {
  for phase in [FlightWish.Phase.turn, .explore, .hover, .goHome, .land, .done] {
    let request = FlightWish(phase: phase, velocity: [0.2, 0, 0], turn: 0.2, gimbalPitch: -0.4)
    #expect(framing(request, waiting: false) == request)
    let waiting = framing(request, waiting: true)
    if phase == .turn || phase == .explore {
      #expect(waiting == FlightWish(phase: .hover))
    } else {
      #expect(waiting == request)
    }
  }
}

@Test func queuedVideoCannotBorrowALaterRecordingStatus() {
  var window = RecordingWindow()
  #expect(!window.includes(1))
  window.observe(Telemetry(receivedAt: 2, flight: .flying, motorsOn: true, recording: true))
  #expect(!window.includes(1))
  #expect(!window.includes(.nan))
  #expect(window.includes(2.1))
  window.observe(Telemetry(receivedAt: 3, flight: .flying, motorsOn: true, recording: false))
  #expect(!window.includes(3.1))
}

@Test func linkSchedulesAreSeededAndFIFO() {
  var seed: UInt64 = 2
  var replay: UInt64 = 2
  var previous = 0
  var losses = 0
  for i in 0..<7200 {
    let a = LinkBudget(bytes: 25001, seed: &seed)
    let b = LinkBudget(bytes: 25001, seed: &replay)
    #expect(a == b && a.packets == 21)
    #expect(a.received > 50 && a.received < 100)
    #expect(a.complete + i * 100 > previous)
    previous = a.complete + i * 100
    losses += a.lost
  }
  #expect(losses > 0 && losses < 7200)
}

@Test func factoryUsesTheSimulatedSite() throws {
  let factory = try Site("factory")
  let centre = try Site("factory-centre")
  let height = SimulatedWorld.profile.halfExtents.y
  #expect(centre.world.launch.position == [0, height, 0])
  #expect(factory.world.launch.position == [2, height, -5])
  #expect(factory.world.home == 8)
  #expect(factory.world.seed == 2)
  #expect(factory.lot.outline == factory.world.space.outline)
  #expect(factory.lot.outline[2] - factory.lot.outline[0] == [110, 66])
}
