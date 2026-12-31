import Testing
@testable import Sortie

@Test func loopbackOnly() async {
  let socket = Socket()
  await #expect(throws: (any Error).self) { try await socket.open(host: "localhost", port: 9003) }
}

import DroneKit
import DroneMission
import Foundation

private func parcel(_ x: Double = 0) -> AreaProposal {
  AreaProposal(id: "a", name: "Porch", source: .found,
    outline: [[x,0],[x+1,0],[x+1,1],[x,1]], error: 0.05, floor: 0.5, ceiling: 2)
}

@Test func answerBoundToExactPictureQuestionAndBattery() {
  let found = FoundArea(area: parcel(), kind: .room, coverage: 0, batteryPercent: 5)
  let q = MissionQuestion(id: "q", target: found, askedAt: 22)
  let receipt = Receipt(questionId: "q", leg: 0, choice: .scan, shown: parcel())
  #expect(receipt.validated(for: q, leg: 0)?.choice == .scan)
  #expect(receipt.validated(for: q, leg: 1) == nil)
  for number in [0.01, 100, Double.nan, Double.infinity] {
    let edited = Receipt(questionId: "q", leg: 0, choice: .scan, shown: parcel(number))
    #expect(edited.validated(for: q, leg: 0) == nil)
  }
  let old = Receipt(questionId: "old", leg: 0, choice: .scan, shown: parcel())
  #expect(old.validated(for: q, leg: 0) == nil)
}

@Test func hostileAndLateAnswersNeverExtendPermission() throws {
  let lot = try Site("home").lot
  let controls = MissionControls(aircraftCeiling: 12, legalCeiling: 10, tieError: 0)
  var guardrail = FlightGuardCore(profile: DroneSimulated.SimulatedWorld.profile, controls: controls)
  let draft = Mission(scan: [Area(lot)], mayFly: [Area(lot)], heightLimit: 3)
  let preview = guardrail.previewMission(draft, at: 1)
  let shown = try #require(preview)
  let confirmed = guardrail.confirmByPersonPress(shown, current: draft, using: controls, at: 2)
  let mission = try #require(confirmed)
  for x in [0.0, 500] {
    var guide = MissionGuide(mission: mission, halfExtents: [0.14,0.06,0.14])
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

import DroneSimulated

import DroneTrack

@Test(arguments: ["home", "ranch"])
func groundPictureHasAnIndependentVisualLock(name: String) async throws {
  let site = try Site(name)
  let tracker = DroneTracker()
  try await tracker.begin(scan: site.spin(), profile: SimulatedWorld.profile)
  var usable = 0
  var sensor = Sensor()
  for i in 0..<18 {
    let time = Double(i) / 10 + 30
    var image = site.world.render(camera: site.world.launch, time: time).picture
    image.luma = sensor.expose(image.luma, channels: 1)
    let t = Telemetry(receivedAt: time, flight: .grounded, motorsOn: false, height: 0,
      velocity: .zero, attitude: .zero, gimbalPitch: 0)
    let pose = await tracker.track(image,telemetry:t)
    if pose.usableLock, let body = pose.body {
      #expect((body.position - site.world.launch.position).norm <= pose.positionBound(age: 0))
      usable += 1
    }
  }
  #expect(usable >= 3)
}
