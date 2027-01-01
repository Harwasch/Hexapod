import DroneKit
import DroneMission
import Foundation
import Testing

@testable import DroneSupport

// The question about the next room, from the door the survey saw to the list after landing. What
// counts as an open door is the survey's business and tested there.

private struct Way: Sendable {
  let id: String
  let x: Double
  let half: Double
  /// A normal door, much too narrow for the air the guard keeps around the drone.
  static let normal = Way(id: "opening-1", x: 2, half: 0.4)
  static let other = Way(id: "opening-2", x: -2, half: 0.4)
  static let wide = Way(id: "opening-1", x: 2, half: 1.45)

  var area: AreaProposal {
    let out = x > 0 ? 1.0 : -1.0
    let (near, far) = (x - out * (half > 1 ? 2.9 : 1.3), x + out * (half > 1 ? 2.5 : 1.2))
    return AreaProposal(
      id: id, name: id == "opening-1" ? "Room 2" : "Room 3", source: .found,
      outline: [[near, -half], [far, -half], [far, half], [near, half]], error: 0.05, floor: 0.1,
      ceiling: 2)
  }

  func seen(_ time: Double) -> SeenOpening? {
    SeenOpening(
      kind: .door, centre: [x, 1, 0], outward: [x > 0 ? 1 : -1, 0],
      target: FoundArea(area: area, kind: .doorway, coverage: 0, batteryPercent: 9),
      picture: CameraFrame(
        time: time, width: 16, height: 16, luma: [UInt8](repeating: 9, count: 256), lens: testLens))
  }
}

private actor Doors: DoorWatch {
  private var ways: [Way]
  private(set) var looks = 0
  init(_ ways: Way...) { self.ways = ways }
  func show(_ ways: Way...) { self.ways = ways }
  func look(_ frame: DoorFrame) -> [SeenOpening] {
    looks += 1
    #expect(frame.depth.time == frame.picture.time && frame.depth.positionBound != nil)
    return ways.compactMap { $0.seen(frame.picture.time) }
  }
}

private actor Page: DronePreview {
  private(set) var boards = [(ms: Int, board: FlightBoard)]()
  private(set) var outcomes = [WebAnswer]()
  private(set) var goodbyes = [Telemetry.Flight]()
  private let change: (@Sendable (WebAnswer) -> WebAnswer)?
  init(_ change: (@Sendable (WebAnswer) -> WebAnswer)? = nil) { self.change = change }
  func decided(_ outcome: WebAnswer) { outcomes.append(outcome) }
  func landed(frame: CameraFrame, pose: PoseEstimate, telemetry: Telemetry, leg: Int) {
    goodbyes.append(telemetry.flight)
  }
  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate, telemetry: Telemetry, leg: Int,
    path: [FlightSample], ahead: WayAhead?, board: FlightBoard?
  ) -> WebAnswer? {
    guard let board else { return nil }
    boards.append((Int(frame.time * 1000), board))
    guard let change, let q = board.question,
      let shown = board.found.first(where: { $0.id == q.target })
    else { return nil }
    return change(
      WebAnswer(
        leg: leg, questionId: q.id, choice: .scan, shown: shown, pictureMs: q.pictureMs))
  }
}

private func asked(
  _ doors: Doors, preview: (any DronePreview)? = nil
) async throws -> (stage: Stage, offer: FlightOffer) {
  let s = try await flying(preview: preview, map: TestMap(), doors: doors)
  try await s.pump { await s.screen.last?.offer != nil }
  return (s, try #require(await s.screen.last?.offer))
}

extension Stage {
  fileprivate func say(
    _ choice: MissionAnswer.Choice = .scan, _ offer: FlightOffer, seen: AreaProposal? = nil
  ) async -> Bool {
    await mission.answer(
      MissionAnswer(questionID: offer.question.id, choice: choice),
      seen: seen ?? offer.question.target.area, pictureMs: offer.door?.pictureMs)
  }
  /// Only the room of the first yes, for the guard and for the explorer.
  fileprivate func onlyThisRoom(_ line: Int = #line) async {
    let at = SourceLocation(fileID: #fileID, filePath: #filePath, line: line, column: 1)
    #expect(await guardian.confirms == 1, sourceLocation: at)
    #expect(await guardian.mission?.mayFly.map(\.id) == ["room"], sourceLocation: at)
    #expect(await aircraft.area?.mayFly.map(\.id) == ["room"], sourceLocation: at)
  }
}

@Test func anOpenDoorIsAskedAboutWhileTheFlightGoesOn() async throws {
  let page = Page()
  let (s, offer) = try await asked(Doors(.normal), preview: page)
  let door = try #require(offer.door)
  #expect(offer.text == "Scan the next room too?" && door.kind == .door)
  #expect(offer.question.target.area == Way.normal.area)
  // The picture on the card is the one the door was seen in, and the web gets that same one.
  #expect(offer.picture.map { Int($0.time * 1000) } == door.pictureMs)
  let first = try #require(await page.boards.first { $0.board.question != nil })
  #expect(first.ms == door.pictureMs && first.board.question?.pictureMs == door.pictureMs)
  #expect(first.board.question?.opening == "door")
  #expect(first.board.found.first == Way.normal.area)
  await s.aircraft.forgetMotion()
  try await s.pump { await s.aircraft.moved }
  #expect(await s.screen.stage == .explore)
  #expect(await s.screen.last?.offer?.question.id == offer.question.id)
  await s.onlyThisRoom()
  s.mission.stop()
  try await s.land()
}

@Test func aYesToANormalDoorIsLeftOver() async throws {
  let page = Page()
  let (s, offer) = try await asked(Doors(.normal), preview: page)
  #expect(await s.say(.scan, offer))
  try await eventually { await s.screen.last?.door?.fits == false }
  #expect(await s.screen.last?.door?.text == "Can’t fit through this door")
  #expect(await s.screen.last?.offer == nil)
  // The scan of this room goes on as if nothing had happened.
  #expect(await s.screen.stage == .explore)
  await s.onlyThisRoom()
  try await s.pump { await page.outcomes.count == 2 }
  #expect(await page.outcomes.map(\.passage) == [nil, "cantFit"])
  #expect(await page.outcomes.allSatisfy { $0.pictureMs == offer.door?.pictureMs })
  try await s.pump(for: 6)
  try await s.pump { await s.screen.last?.door == nil }
  #expect(await s.say(.scan, offer) == false)
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.next != nil }
  let last = try #require(await s.screen.last)
  #expect(last.leftOver == [LeftOver(name: "Room 2", kind: .door)])
  #expect(!last.missing.contains("Room 2") && !last.closed.contains("Room 2"))
  // A room it never got into starts anew from there, with its own yes.
  #expect(last.next?.site.mayFly.map(\.id) == ["room"])
  #expect(last.next?.scan.contains { $0.name == "Room 2" } == false)
  #expect(last.next?.asked.count == 1 && last.next?.offered == [Way.normal.area])
  try await eventually { await page.goodbyes == [.grounded] }
  try await s.mission.close()
}

@Test func aYesThatCouldFitStillNeedsTheGuardAndTheExplorer() async throws {
  let page = Page()
  let (s, offer) = try await asked(Doors(.wide), preview: page)
  let area = offer.question.target.area
  #expect(await s.say(.scan, offer))
  #expect(await s.guardian.confirms == 2)
  #expect(await s.guardian.mission?.mayFly.last?.proposal == area)
  #expect(await s.guardian.mission?.mayFly.count == 2)
  #expect(await s.aircraft.area?.mayFly.map(\.id) == ["room", area.id])
  try await eventually { await s.screen.last?.door?.text == "Waiting" }
  #expect(await s.say(.scan, offer) == false)
  #expect(await s.guardian.confirms == 2)
  // The explorer tried and gave up: the area goes back, and the room is listed after landing.
  await s.aircraft.giveUp(area.id)
  try await s.pump { await s.screen.last?.door?.fits == false }
  #expect(await s.guardian.withdrawn == [area.id])
  try await s.pump { await s.aircraft.area?.mayFly.map(\.id) == ["room"] }
  try await s.pump { await page.outcomes.last?.passage == "cantFit" }
  try await s.pump { await page.boards.last?.board.mayFly.map(\.id) == ["room"] }
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.next != nil }
  #expect(await s.screen.last?.leftOver.map(\.name) == ["Room 2"])
  #expect(await s.screen.last?.next?.site.mayFly.map(\.id) == ["room"])
  try await s.mission.close()
}

@Test(arguments: [MissionAnswer.Choice.notNow, .dontAsk, nil])
func aNoOrNoAnswerStaysOutForGood(choice: MissionAnswer.Choice?) async throws {
  let (s, offer) = try await asked(Doors(.normal))
  if let choice { #expect(await s.say(choice, offer)) }
  try await s.pump { await s.screen.last?.offer == nil }
  #expect(await s.say(.scan, offer) == false)
  // Longer than the guide waits between two questions.
  try await s.pump(for: 66)
  #expect(await s.screen.last?.offer == nil)
  #expect(await s.screen.last?.door == nil)
  await s.onlyThisRoom()
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.stage == .swap }
  #expect(await s.screen.last?.leftOver.isEmpty == true)
  try await s.mission.close()
}

@Test func onlyThePictureAndPlaceThatWereShownCount() async throws {
  let (s, offer) = try await asked(Doors(.normal, .other))
  let ms = try #require(offer.door?.pictureMs)
  let area = offer.question.target.area
  let yes = MissionAnswer(questionID: offer.question.id, choice: .scan)
  let wider = area.with(outline: area.outline.map { $0 * 1.01 })
  #expect(await s.mission.answer(yes, seen: area) == false)
  #expect(await s.mission.answer(yes, seen: area, pictureMs: ms + 1) == false)
  #expect(await s.mission.answer(yes, seen: wider, pictureMs: ms) == false)
  #expect(await s.mission.answer(yes, seen: Way.other.area, pictureMs: ms) == false)
  let old = MissionAnswer(questionID: "old", choice: .scan)
  #expect(await s.mission.answer(old, seen: area, pictureMs: ms) == false)
  #expect(await s.screen.last?.offer?.question.id == offer.question.id)
  await s.onlyThisRoom()
  s.mission.stop()
  try await s.land()
}

private let forged: [@Sendable (WebAnswer) -> WebAnswer] = [
  {
    WebAnswer(
      leg: $0.leg, questionId: $0.questionId, choice: .scan, shown: $0.shown,
      pictureMs: ($0.pictureMs ?? 0) + 1)
  },
  { WebAnswer(leg: $0.leg, questionId: $0.questionId, choice: .scan, shown: $0.shown) },
  {
    WebAnswer(
      leg: $0.leg, questionId: $0.questionId, choice: .scan, shown: Way.other.area,
      pictureMs: $0.pictureMs)
  },
]

@Test(arguments: forged.indices)
func aForgedWebYesToADoorAddsNothing(index: Int) async throws {
  let page = Page(forged[index])
  let (s, _) = try await asked(Doors(.wide), preview: page)
  try await s.pump(for: 3)
  await s.onlyThisRoom()
  #expect(await page.outcomes.isEmpty)
  s.mission.stop()
  try await s.land()
}

@Test func aWebYesToADoorTakesTheSamePath() async throws {
  let page = Page { $0 }
  let s = try await flying(preview: page, map: TestMap(), doors: Doors(.wide))
  try await s.pump { await s.guardian.confirms == 2 }
  try await s.pump { await page.outcomes.count == 1 }
  #expect(await page.outcomes.first?.choice == .scan)
  try await s.pump { await s.aircraft.area?.mayFly.count == 2 }
  s.mission.stop()
  try await s.land()
}

@Test func aYesAfterTheLandingBeganDoesNothing() async throws {
  let (s, offer) = try await asked(Doors(.wide))
  s.mission.stop()
  #expect(await s.say(.scan, offer) == false)
  try await s.pump { await s.aircraft.lands > 0 }
  #expect(await s.say(.scan, offer) == false)
  #expect(await s.screen.last?.offer == nil)
  #expect(await s.screen.last?.door == nil)
  await s.aircraft.ground()
  try await s.pump { await s.screen.stage == .swap }
  #expect(await s.say(.scan, offer) == false)
  // Not asked again on the ground either.
  for _ in 0..<1700 { s.clock.advance() }
  try await Task.sleep(for: .seconds(1.3))
  #expect(await s.screen.last?.offer == nil)
  await s.onlyThisRoom()
  try await s.mission.close()
}

@Test func stopWhileTheGuardAnswersLeavesTheRoomOver() async throws {
  let (s, offer) = try await asked(Doors(.wide))
  await s.guardian.hold()
  let yes = Task { await s.say(.scan, offer) }
  try await eventually { await s.guardian.waiting }
  s.mission.stop()
  await s.guardian.release()
  _ = await yes.value
  #expect(await s.guardian.withdrawn == [offer.question.target.id])
  #expect(await s.aircraft.area?.mayFly.map(\.id) == ["room"])
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.leftOver.isEmpty == false }
  try await s.mission.close()
}

@Test func aSecondDoorWaitsForTheFirst() async throws {
  let doors = Doors(.normal)
  let (s, offer) = try await asked(doors)
  // The drone turned and now sees only the other door. The card keeps the first.
  await doors.show(.other)
  try await s.pump(for: 5)
  #expect(await s.screen.last?.offer?.question.id == offer.question.id)
  #expect(await s.say(.scan, offer))
  try await eventually { await s.screen.last?.door?.fits == false }
  try await s.pump(for: 3)
  #expect(await s.screen.last?.offer == nil)
  try await s.pump { await s.screen.last?.offer != nil }
  let next = try #require(await s.screen.last?.offer)
  #expect(next.question.target.area == Way.other.area)
  #expect(await s.say(.scan, offer) == false)
  #expect(await s.say(.scan, next, seen: Way.normal.area) == false)
  #expect(await s.say(.notNow, next))
  await s.onlyThisRoom()
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.leftOver.isEmpty == false }
  #expect(await s.screen.last?.leftOver.map(\.name) == ["Room 2"])
  try await s.mission.close()
}

@Test func theNextBatteryDoesNotAskAboutTheSameDoor() async throws {
  let doors = Doors(.normal)
  let (s, offer) = try await asked(doors)
  #expect(await s.say(.notNow, offer))
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.next != nil }
  try await s.pump { await s.screen.last?.checkpoint != nil }
  let last = try #require(await s.screen.last)
  try await s.mission.close()
  var flow = last.flow
  flow.swap(try #require(last.checkpoint))
  let second = try await flying(
    flow, plan: last.next, map: TestMap(), doors: doors, clock: s.clock)
  let before = await doors.looks
  try await second.pump { await doors.looks > before + 3 }
  #expect(await second.screen.last?.offer == nil)
  // A door it has not asked about yet is another matter.
  await doors.show(.other)
  try await second.pump { await second.screen.last?.offer != nil }
  #expect(await second.screen.last?.offer?.question.target.area == Way.other.area)
  second.mission.stop()
  try await second.land()
}

@Test func plainGroundAndADoorAreBothAskedAbout() async throws {
  let s = try await flying(plan: rightSide(), map: TestMap(), doors: Doors(.normal))
  var doors = [Bool]()
  var times = [Double]()
  for turn in 0..<2 {
    if turn == 1 { try await s.pump(for: 60) }
    try await s.pump { await s.screen.last?.offer != nil }
    let offer = try #require(await s.screen.last?.offer)
    doors.append(offer.door != nil)
    times.append(offer.question.askedAt)
    #expect(await s.say(.notNow, offer))
  }
  // One of each, a minute apart, and then neither again.
  #expect(Set(doors) == [true, false] && times[1] - times[0] >= 60)
  try await s.pump(for: 65)
  #expect(await s.screen.last?.offer == nil)
  #expect(await s.guardian.confirms == 1)
  s.mission.stop()
  try await s.land()
}

@Test func safetyTakesTheCardAway() async throws {
  let (s, offer) = try await asked(Doors(.wide))
  await s.aircraft.blindfold(true)
  try await s.pump { await s.screen.last?.line == .below }
  #expect(await s.screen.last?.offer == nil)
  #expect(await s.say(.scan, offer) == false)
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  await s.onlyThisRoom()
  try await s.land()
}

@Test func aMissingMeasurementIsNoQuestion() async throws {
  // Pictures, but no measured depth with them.
  let doors = Doors(.normal)
  let s = try await ready(map: TestMap(), doors: doors)
  await s.aircraft.unmeasure()
  #expect(await s.slide() == true)
  await s.aircraft.fly()
  try await s.pump { await s.screen.stage == .explore }
  try await s.pump(for: 5)
  #expect(await doors.looks == 0)
  #expect(await s.screen.last?.offer?.door == nil)
  s.mission.stop()
  try await s.land()
  // No watch, because nobody measured how the phone's spin fits the drone's view.
  let t = try await flying(map: TestMap(beyond: true, door: true))
  try await t.pump(for: 20)
  #expect(await t.screen.last?.offer == nil)
  t.mission.stop()
  try await t.land()
}
