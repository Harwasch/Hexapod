import DroneKit
import DroneMission
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

/// The left side of the room, found while only the right side is planned. Or, `beyond` the walls, a
/// passage of one cell and the room it leads to.
final class TestMap: MissionMap, Sendable {
  let step = 0.2
  let columns: Mutex<Range<Int>>
  private let beyond: Bool
  private let narrow: Bool
  /// The map saw that the way there is a doorway.
  private let door: Bool
  /// `narrow`: the drone would fit in the passage, but not with the wind it has to allow for.
  init(beyond: Bool = false, narrow: Bool = false, door: Bool = false) {
    self.door = door
    self.beyond = beyond
    self.narrow = narrow
    columns = Mutex(beyond ? 15..<25 : -5..<0)
  }
  let coverage = Mutex(0.0)
  var cells: [MissionCell] {
    let seen = coverage.withLock { $0 }
    let found = columns.withLock { $0 }.flatMap { x in
      (beyond ? -5..<5 : -3..<3).map { z in
        MissionCell(
          x: x, z: z, lower: 1, upper: 2, roof: true, coverage: 0, batteryPercent: 0.1,
          passage: door ? .doorway : nil)
      }
    }
    let passage = (beyond ? 6..<15 : 6..<6).map { x in
      MissionCell(
        x: x, z: 0, lower: 1, upper: 2, roof: true, coverage: 0, batteryPercent: 0.1,
        station: narrow ? nil : 1...2)
    }
    // The planned side, with one empty column in between so it stays an area of its own.
    let planned = (1..<6).flatMap { x in
      (-3..<3).map { z in
        MissionCell(
          x: x, z: z, lower: 1, upper: 2, roof: true, coverage: seen, batteryPercent: 0.1)
      }
    }
    return found + passage + planned
  }
}

private actor Guide: MissionAdvisor {
  private(set) var requests = [MissionGuide.Request]()
  private let reply: String?
  private let never: Bool
  init(_ reply: String? = nil, never: Bool = false) { (self.reply, self.never) = (reply, never) }
  func advise(_ request: MissionGuide.Request, mission: Mission, picture: CameraFrame?) async
    -> Data?
  {
    requests.append(request)
    while never { try? await Task.sleep(for: .milliseconds(20)) }
    return reply.map { Data($0.utf8) }
  }
}

/// The owner's page: says yes to every question it is shown, the way the test wants.
private actor Web: DronePreview {
  private(set) var boards = [FlightBoard]()
  private var change: (@Sendable (WebAnswer) -> WebAnswer)?
  private(set) var answers = 0
  /// What the phone said it had decided.
  private(set) var outcomes = [WebAnswer]()
  private var paused = false
  private var waiting: CheckedContinuation<Void, Never>?
  var held: Bool { waiting != nil }
  func pause() { paused = true }
  func resume() {
    paused = false
    waiting?.resume()
    waiting = nil
  }
  func decided(_ outcome: WebAnswer) { outcomes.append(outcome) }
  init(_ change: (@Sendable (WebAnswer) -> WebAnswer)?) { self.change = change }
  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate, telemetry: Telemetry, leg: Int,
    path: [FlightSample], ahead: WayAhead?, board: FlightBoard?
  ) async -> WebAnswer? {
    guard let board else { return nil }
    boards.append(board)
    guard let change, let q = board.question, let shown = board.found.first(where: { $0.id == q.target })
    else { return nil }
    answers += 1
    if paused { await withCheckedContinuation { waiting = $0 } }
    return change(WebAnswer(leg: leg, questionId: q.id, choice: .scan, shown: shown))
  }
}

private func testRoom() throws -> SpinRoom {
  try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
}

func rightSide() throws -> FlightPlan {
  var plan = FlightPlan(.room(try testRoom()))
  let fits = plan.outline([[0.1, -1], [1.4, -1], [1.4, 1], [0.1, 1]], source: .drawn)
  #expect(fits)
  return plan
}

private func asked(
  advisor: (any MissionAdvisor)? = nil, preview: (any DronePreview)? = nil, map: TestMap = TestMap()
) async throws -> (stage: Stage, offer: FlightOffer) {
  let s = try await flying(plan: rightSide(), advisor: advisor, preview: preview, map: map)
  try await s.pump { await s.screen.last?.offer != nil }
  return (s, try #require(await s.screen.last?.offer))
}

extension Stage {
  /// Everything the drone may do: nothing here may change without a person.
  fileprivate func unchanged(_ line: Int = #line) async throws {
    let held = try #require(await guardian.mission)
    let first = Mission(
      scan: Array(held.scan.prefix(1)), mayFly: Array(held.mayFly.prefix(1)), avoid: [],
      launches: [], heightLimit: held.heightLimit, order: ["mine"])
    let encoder = JSONEncoder()
    encoder.outputFormatting = .sortedKeys
    let bytes = try (encoder.encode(held), encoder.encode(first))
    let where_ = SourceLocation(fileID: #fileID, filePath: #filePath, line: line, column: 1)
    #expect(bytes.0 == bytes.1, sourceLocation: where_)
    #expect(await guardian.confirms == 1, sourceLocation: where_)
    #expect(await aircraft.area?.scan.map(\.id) == ["mine"], sourceLocation: where_)
    #expect(await aircraft.area?.mayFly.map(\.id) == ["room"], sourceLocation: where_)
  }
}

/// Not inside the tests: they await, and a World may not live across that.
private func allows(_ mission: Mission, _ x: Double, _ y: Double, _ z: Double) -> Bool {
  mission.allows(World(x, y, z), halfExtents: World(0.3, 0.2, 0.3))
}

private func scan(_ offer: FlightOffer) -> MissionAnswer {
  MissionAnswer(questionID: offer.question.id, choice: .scan)
}

@Test func yesGoesThroughTheGuardToTheExplorer() async throws {
  let (s, offer) = try await asked()
  let area = offer.question.target.area
  // The card and the guard hold the same outline, and asking alone changed nothing.
  #expect(offer.shown?.draft.mayFly.last?.proposal == area)
  try await s.unchanged()
  #expect(await s.mission.answer(scan(offer), seen: area))
  #expect(await s.guardian.confirms == 2)
  try await s.pump { await s.aircraft.area?.scan.count == 2 }
  let mission = try #require(await s.aircraft.area)
  #expect(mission.isConfirmed)
  #expect(mission.scan.last?.proposal == area)
  // The explorer has the guard's own mission, not one put together on the way.
  #expect(await s.guardian.mission?.mayFly == mission.mayFly)
  #expect(mission.mayFly.map(\.id) == ["room", area.id])
  // The same yes again, later and twice.
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  try await s.pump(for: 1)
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  #expect(await s.guardian.confirms == 2)
  s.mission.stop()
  try await s.land()
}

@Test func aYesBeyondTheRoomOpensExactlyWhatWasShown() async throws {
  let map = TestMap(beyond: true)
  let (s, offer) = try await asked(map: map)
  let area = offer.question.target.area
  let room = try #require(await s.guardian.mission)
  // It starts inside the room, goes through the passage, and ends past the walls at 2 m.
  let xs = area.outline.map(\.x)
  #expect(xs.min()! < 1.5 && xs.max()! > 4.8)
  #expect(offer.shown?.draft == room.proposingAddition(area))
  #expect(!allows(room, 4, 1.5, 0))
  try await s.unchanged()
  #expect(await s.mission.answer(scan(offer), seen: area))
  let mission = try #require(await s.guardian.mission)
  #expect(mission.mayFly.map(\.proposal) == room.mayFly.map(\.proposal) + [area])
  #expect(allows(mission, 4, 1.5, 0))
  for (x, y, z) in [
    (4, 1.5, 2), (4, 1.5, -2), (6, 1.5, 0), (2.4, 1.5, 1), (4, 2.6, 0), (-3, 1.5, 0.0),
  ] {
    #expect(!allows(mission, x, y, z))
  }
  try await s.pump { await s.aircraft.area?.mayFly.count == 2 }
  #expect(await s.aircraft.area?.mayFly == mission.mayFly)
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  #expect(await s.guardian.mission == mission)

  // The next battery keeps that ground, as a proposal that needs its own yes.
  map.coverage.withLock { $0 = 1 }
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.next != nil }
  let next = try #require(await s.screen.last?.next)
  let id = "leg0:" + area.id
  #expect(next.site.mayFly.map(\.id) == ["room", id] && next.scan.contains { $0.id == id })
  #expect(next.draft.mayFly.allSatisfy { $0.confirmedAt == nil })
  #expect(next.site.mayFly.last?.outline == area.outline)
  try await s.mission.close()
}

@Test func groundItCannotEnterIsNamedAfterLandingAndNeverAsked() async throws {
  let web = Web(nil)
  let map = TestMap(beyond: true, narrow: true)
  let s = try await flying(plan: rightSide(), preview: web, map: map)
  try await s.pump(for: 20)
  #expect(await s.screen.last?.offer == nil)
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.closed.isEmpty == false }
  let last = try #require(await s.screen.last)
  #expect(last.closed.count == 1 && last.offer == nil)
  // The next battery doesn't plan for it either.
  #expect(last.next?.scan.contains { $0.id.hasPrefix("leg0:") } != true)
  #expect(await web.boards.allSatisfy { $0.question == nil })
  try await s.mission.close()
}

@Test func theGuardsShortLineStaysLongEnoughToRead() async throws {
  #expect(FlightNotice.window.rawValue == "Close the window")
  let s = try await flying(plan: rightSide())
  #expect(await s.screen.last?.notice == nil)
  await s.guardian.warn(.window)
  try await s.pump { await s.screen.last?.notice == .window }
  await s.guardian.warn(nil)
  try await s.pump(for: 2)
  #expect(await s.screen.last?.notice == .window)
  try await s.pump(for: 4)
  #expect(await s.screen.last?.notice == nil)
  s.mission.stop()
  try await s.land()
}

@Test func thePropertyLineOnThePhoneHoldsForQuestionsToo() async throws {
  var place = FlightSite.room(try testRoom())
  place.held.append(
    AreaProposal(
      id: "lot", name: "Lot", source: .parcel, outline: [[-9, -9], [3.5, -9], [3.5, 9], [-9, 9]],
      error: 0.05))
  var plan = FlightPlan(place)
  let fits = plan.outline([[0.1, -1], [1.4, -1], [1.4, 1], [0.1, 1]], source: .drawn)
  #expect(fits)
  let s = try await flying(plan: plan, map: TestMap(beyond: true))
  try await s.pump(for: 4)
  #expect(await s.screen.last?.offer == nil)
  try await s.unchanged()
  s.mission.stop()
  try await s.land()
}

@Test(arguments: [MissionAnswer.Choice.notNow, .dontAsk, nil], [false, true])
func anythingButYesChangesNothing(choice: MissionAnswer.Choice?, beyond: Bool) async throws {
  let (s, offer) = try await asked(map: TestMap(beyond: beyond))
  if let choice {
    let answer = MissionAnswer(questionID: offer.question.id, choice: choice)
    #expect(await s.mission.answer(answer, seen: offer.question.target.area))
  }
  // No answer: the question goes away by itself after half a minute.
  try await s.pump { await s.screen.last?.offer == nil }
  #expect(await s.mission.answer(scan(offer), seen: offer.question.target.area) == false)
  try await s.pump(for: 2)
  try await s.unchanged()
  s.mission.stop()
  try await s.land()
}

@Test(arguments: [
  #"{"action":"ask","ids":["area-1"],"outline":[[-9,-9],[9,-9],[9,9]]}"#,
  #"{"action":"scan","ids":["area-1"]}"#, #"{"action":"ask","ids":["next-door"]}"#,
  #"{"action":"ask","ids":["area-1"]}"#, #"{"action":"nothing","ids":[]}"#,
], [false, true])
func theGuideAloneAddsNothing(reply: String, beyond: Bool) async throws {
  let guide = Guide(reply)
  let s = try await flying(plan: rightSide(), advisor: guide, map: TestMap(beyond: beyond))
  try await s.pump { await !guide.requests.isEmpty }
  try await s.pump(for: 4)
  // Whatever it sent, a question can only show an outline of the phone's own map.
  if let offer = await s.screen.last?.offer {
    let known = await guide.requests.first?.areas.map(\.area) ?? []
    #expect(known.contains(offer.question.target.area))
  }
  try await s.unchanged()
  s.mission.stop()
  try await s.land()
}

@Test func aSilentGuideLeavesItToThePhone() async throws {
  let (s, offer) = try await asked(advisor: Guide(never: true))
  #expect(offer.question.text == "Scan this area too?")
  try await s.unchanged()
  s.mission.stop()
  try await s.land()
}

@Test func aChangedOutlineBeyondTheRoomIsNoYesEither() async throws {
  let map = TestMap(beyond: true)
  let (s, offer) = try await asked(map: map)
  let area = offer.question.target.area
  let wider = area.with(outline: area.outline.map { $0 * 1.01 })
  #expect(await s.mission.answer(scan(offer), seen: wider) == false)
  map.columns.withLock { $0 = 15..<20 }
  try await eventually { await s.screen.last?.offer == nil }
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  try await s.unchanged()
  s.mission.stop()
  try await s.land()
}

@Test func aChangedOutlineNeedsANewQuestion() async throws {
  let map = TestMap()
  let (s, offer) = try await asked(map: map)
  let area = offer.question.target.area
  let wider = area.with(outline: [[-1.6, -0.6], [0, -0.6], [0, 0.6], [-1.6, 0.6]])
  #expect(await s.mission.answer(scan(offer), seen: wider) == false)
  // More of the same area turns up: the question keeps the outline the person is looking at.
  map.columns.withLock { $0 = -6..<0 }
  try await Task.sleep(for: .seconds(1.3))
  #expect(await s.screen.last?.offer?.question.target.area == area)
  // Part of it turns out not to be free: that question is over.
  map.columns.withLock { $0 = -3..<0 }
  try await eventually { await s.screen.last?.offer == nil }
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  try await s.unchanged()
  s.mission.stop()
  try await s.land()
}

@Test func theFirstOfTwoAnswersCounts() async throws {
  let (s, offer) = try await asked()
  let area = offer.question.target.area
  let id = offer.question.id
  await s.guardian.hold()
  let phone = Task { await s.mission.answer(scan(offer), seen: area) }
  try await eventually { await s.guardian.waiting }
  // The page's answer comes while the guard still works on the phone's.
  for choice in [MissionAnswer.Choice.scan, .notNow, .dontAsk] {
    #expect(await s.mission.answer(.init(questionID: id, choice: choice), seen: area) == false)
  }
  await s.guardian.release()
  #expect(await phone.value)
  #expect(await s.guardian.confirms == 2)
  #expect(await s.aircraft.area?.scan.count == 2)
  s.mission.stop()
  try await s.land()
}

@Test func stopWhileTheGuardAnswersTakesTheAreaBack() async throws {
  let (s, offer) = try await asked()
  await s.guardian.hold()
  let yes = Task { await s.mission.answer(scan(offer), seen: offer.question.target.area) }
  try await eventually { await s.guardian.waiting }
  s.mission.stop()
  await s.guardian.release()
  #expect(await yes.value == false)
  #expect(await s.guardian.withdrawn == [offer.question.target.id])
  #expect(await s.aircraft.area?.scan.map(\.id) == ["mine"])
  try await s.land()
}

@Test(arguments: [false, true])
func anAnswerDuringTheReturnOrAfterLandingAddsNothing(beyond: Bool) async throws {
  let (s, offer) = try await asked(map: TestMap(beyond: beyond))
  let area = offer.question.target.area
  s.mission.stop()
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  try await s.pump { await s.screen.last?.offer == nil }
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  await s.aircraft.ground()
  try await s.pump { await s.screen.stage == .swap }
  #expect(await s.mission.answer(scan(offer), seen: area) == false)
  try await s.unchanged()
  // Asked again on the ground, a yes only goes into the next battery's plan.
  for _ in 0..<1600 { s.clock.advance() }
  try await eventually { await s.screen.last?.offer != nil }
  let again = try #require(await s.screen.last?.offer)
  #expect(again.question.id != offer.question.id && again.shown == nil)
  #expect(await s.mission.answer(scan(again), seen: area))
  try await eventually { await s.screen.last?.next?.scan.count == 2 }
  #expect(await s.screen.last?.next?.site.mayFly.count == (beyond ? 2 : 1))
  try await s.unchanged()
  try await s.mission.close()
}

@Test func aWebYesTakesTheSamePath() async throws {
  let web = Web { $0 }
  let s = try await flying(plan: rightSide(), preview: web, map: TestMap())
  try await s.pump { await s.aircraft.area?.scan.count == 2 }
  #expect(await s.guardian.confirms == 2)
  // The server hears what the phone decided, and the next map no longer asks.
  try await s.pump { await web.outcomes.count == 1 }
  let outcome = try #require(await web.outcomes.first)
  #expect(outcome.choice == .scan && outcome.shown.id == "area-1")
  try await s.pump { await web.boards.last?.scan.count == 2 }
  #expect(await web.boards.last?.question == nil)
  #expect(await web.boards.last?.mayFly.map(\.id) == ["room", "area-1"])
  s.mission.stop()
  try await s.land()
}

private let hostile: [@Sendable (WebAnswer) -> WebAnswer] = [
  { WebAnswer(leg: $0.leg + 1, questionId: $0.questionId, choice: .scan, shown: $0.shown) },
  { WebAnswer(leg: $0.leg, questionId: "old", choice: .scan, shown: $0.shown) },
  {
    WebAnswer(
      leg: $0.leg, questionId: $0.questionId, choice: .scan,
      shown: $0.shown.with(outline: [[-9, -9], [9, -9], [9, 9], [-9, 9]]))
  },
]

@Test(arguments: hostile.indices, [false, true])
func aWrongWebAnswerAddsNothing(index: Int, beyond: Bool) async throws {
  let web = Web(hostile[index])
  let s = try await flying(plan: rightSide(), preview: web, map: TestMap(beyond: beyond))
  try await s.pump { await web.answers > 0 }
  try await s.pump(for: 1)
  try await s.unchanged()
  #expect(await web.outcomes.isEmpty)
  s.mission.stop()
  try await s.land()
}

@Test func thePhoneFirstAndThenTheWeb() async throws {
  // The page's yes is on its way while the person at the phone says no.
  let web = Web { $0 }
  await web.pause()
  let s = try await flying(plan: rightSide(), preview: web, map: TestMap())
  try await s.pump { await s.screen.last?.offer != nil }
  let offer = try #require(await s.screen.last?.offer)
  try await s.pump { await web.held }
  let area = offer.question.target.area
  #expect(await s.mission.answer(.init(questionID: offer.question.id, choice: .notNow), seen: area))
  await web.resume()
  try await s.pump(for: 1)
  try await s.unchanged()
  #expect(await web.outcomes.map(\.choice) == [.notNow])
  s.mission.stop()
  try await s.land()
}

@Test func theNextBatteryKeepsTheMissionAndCoverage() async throws {
  let map = TestMap()
  let (s, offer) = try await asked(map: map)
  #expect(await s.mission.answer(scan(offer), seen: offer.question.target.area))
  // The planned side is finished, the added one is not.
  map.coverage.withLock { $0 = 1 }
  try await s.pump { await s.aircraft.area?.scan.map(\.id) == [offer.question.target.id] }
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump { await s.screen.last?.next != nil }
  let last = try #require(await s.screen.last)
  let next = try #require(last.next)
  #expect(last.missing == [offer.question.target.area.name])
  #expect(next.scan.map(\.outline) == [offer.question.target.area.outline])
  #expect(next.launches == [testPose.position])
  try await s.mission.close()

  var flow = last.flow
  flow.swap(try #require(last.checkpoint))
  let second = try await ready(flow, plan: next, map: map, clock: s.clock)
  try await second.pump { await second.screen.last?.area != nil }
  // Kept, but only as a proposal: the new battery's guard has confirmed nothing yet.
  #expect(await second.screen.last?.area?.draft.scan.allSatisfy { $0.confirmedAt == nil } == true)
  #expect(await second.aircraft.area == nil)
  #expect(await second.slide())
  #expect(await second.aircraft.resume == Data([7]))
  #expect(await second.aircraft.area?.launches.contains(testPose.position) == true)
  #expect(await second.aircraft.area?.scan.map(\.outline) == next.scan.map(\.outline))
  await second.aircraft.fly()
  second.mission.stop()
  try await second.pump { await second.aircraft.lands > 0 }
  try await second.land()
}
