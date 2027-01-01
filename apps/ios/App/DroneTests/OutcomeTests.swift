import DroneKit
import DroneMission
import Foundation
import Testing

@testable import DroneSupport

// The server keeps the first answer it gets and takes one only while its board shows the question.
// The phone has always decided by itself before it says anything here.

private actor Server: MissionWire {
  private(set) var question: String?
  private(set) var answer: WebAnswer?
  private(set) var calls = [String]()
  private var online = true
  private var refusals = 0
  func go(online: Bool) { self.online = online }
  func refuse(_ count: Int) { refusals = count }
  func press(_ value: WebAnswer) -> Bool {
    guard question == value.questionId, answer == nil else { return false }
    answer = value
    return true
  }
  func send(_ method: String, path: String, body: Data, seconds: Double) throws -> Data {
    guard online else { throw URLError(.notConnectedToInternet) }
    if path.hasSuffix("/answer"),
      let value = try? JSONDecoder().decode(WebAnswer.self, from: body), let end = value.passage
    {
      calls.append(end)
      guard answer?.questionId == value.questionId else { throw URLError(.badServerResponse) }
      return Data("{}".utf8)
    }
    let name = path.hasSuffix("/answer") ? "answer" : method == "PUT" ? "map" : "picture"
    if name != "picture" { calls.append(name) }
    if name == "answer" {
      let value = try JSONDecoder().decode(WebAnswer.self, from: body)
      if refusals > 0 {
        refusals -= 1
        throw URLError(.badServerResponse)
      }
      guard question == value.questionId else { throw URLError(.badServerResponse) }
      let won = press(value)
      return Data(#"{"won":\#(won)}"#.utf8)
    }
    guard name == "map" else { return Data(#"{"sensorId":"\#(UUID())"}"#.utf8) }
    let json = try JSONSerialization.jsonObject(with: body) as? [String: Any]
    question = (json?["question"] as? [String: Any])?["id"] as? String
    guard let answer else { return Data("{}".utf8) }
    return Data(#"{"answer":\#(String(decoding: try JSONEncoder().encode(answer), as: UTF8.self))}"#.utf8)
  }
}

private let area = AreaProposal(
  id: "area-1", name: "Room", source: .found, outline: [[0, 0], [1, 0], [1, 1], [0, 1]], error: 0.1,
  floor: 1, ceiling: 2)

private struct Phone {
  let server = Server()
  let sender: PreviewSender
  private let mission: Mission
  init() throws {
    let room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
    mission = FlightPlan(.room(room)).draft
    sender = PreviewSender(
      start: PreviewStart(scanId: UUID(), spinScanId: nil, name: "fixture", simulated: true),
      transport: server, weak: { false }, jpeg: { _, _ in Data([255, 216, 255, 217]) })
  }
  /// One second of flight, with or without the question still open on the phone.
  func look(asking: Bool, flight: Telemetry.Flight = .flying, leg: Int = 0, door: Bool? = nil)
    async throws -> WebAnswer?
  {
    try await Task.sleep(for: .milliseconds(1050))
    let now = ProcessInfo.processInfo.systemUptime
    let board = FlightBoard(
      FlightTalk(mission, testProfile),
      areas: [FoundArea(area: area, kind: .room, coverage: 0, batteryPercent: 3)],
      question: asking
        ? .init(id: "q", target: area.id, batteryPercent: 3, expiresAt: "2026-01-01T00:00:00Z",
          opening: door == nil ? nil : "door",
          // The very picture that goes out with it, or one from before.
          pictureMs: door.map { Int(now * 1000) - ($0 ? 0 : 400) }) : nil)
    return await sender.send(
      frame: CameraFrame(time: now, width: 2, height: 2, luma: [1, 2, 3, 4], lens: testLens),
      depth: DepthView(
        time: now, width: 2, height: 2, metres: [1, 1, 1, 1], lens: testLens, camera: testPose,
        relativeError: 0.02),
      pose: estimate(now), telemetry: sample(now, flight), leg: leg, path: [],
      ahead: nil, board: board)
  }
}

private func said(_ choice: MissionAnswer.Choice, leg: Int = 0) -> WebAnswer {
  WebAnswer(leg: leg, questionId: "q", choice: choice, shown: area)
}

@Test func thePhoneFirst() async throws {
  let p = try Phone()
  #expect(try await p.look(asking: true) == nil)
  await p.sender.decided(said(.notNow))
  // From here on a tap on the page is too late, and the page is told by whom.
  #expect(await p.server.press(said(.scan)) == false)
  #expect(await p.server.answer?.choice == .notNow)
  _ = try await p.look(asking: false)
  #expect(await p.server.question == nil)
  #expect(await p.server.calls == ["map", "answer", "map"])
}

@Test func theWebFirst() async throws {
  let p = try Phone()
  _ = try await p.look(asking: true)
  #expect(await p.server.press(said(.scan)))
  // It comes back with the next map, the phone acts on it and says the same.
  #expect(try await p.look(asking: true) == said(.scan))
  await p.sender.decided(said(.scan))
  _ = try await p.look(asking: false)
  #expect(await p.server.answer == said(.scan))
  #expect(await p.server.question == nil)
}

@Test func bothAtOnce() async throws {
  let p = try Phone()
  _ = try await p.look(asking: true)
  // The page's yes reaches the server first, while the phone has already said no.
  #expect(await p.server.press(said(.scan)))
  await p.sender.decided(said(.notNow))
  _ = try await p.look(asking: false)
  // The phone doesn't argue or repeat itself. The question is gone from the page.
  #expect(await p.server.question == nil)
  #expect(await p.server.calls == ["map", "answer", "map"])
}

@Test func aFailedMessageIsTriedAgainBeforeTheNextMap() async throws {
  let p = try Phone()
  _ = try await p.look(asking: true)
  await p.server.refuse(1)
  await p.sender.decided(said(.scan))
  #expect(await p.server.answer == nil)
  _ = try await p.look(asking: false)
  #expect(await p.server.answer == said(.scan))
  #expect(await p.server.calls == ["map", "answer", "answer", "map"])
}

@Test func anAnswerTheServerNeverTakesOnlyTakesTheQuestionAway() async throws {
  let p = try Phone()
  _ = try await p.look(asking: true)
  await p.server.refuse(99)
  await p.sender.decided(said(.scan))
  for _ in 0..<3 { _ = try await p.look(asking: false) }
  #expect(await p.server.question == nil)
  #expect(await p.server.answer == nil)
  #expect(await p.server.calls == ["map", "answer", "answer", "answer", "answer", "map"])
}

@Test(arguments: [(Telemetry.Flight.landing, 0), (.flying, 1)])
func nothingIsSentAboutAFlightThatIsOver(flight: Telemetry.Flight, leg: Int) async throws {
  let p = try Phone()
  _ = try await p.look(asking: true)
  await p.server.go(online: false)
  await p.sender.decided(said(.scan))
  await p.server.go(online: true)
  _ = try await p.look(asking: false, flight: flight, leg: leg)
  #expect(await !p.server.calls.contains("answer"))
  #expect(await p.server.answer == nil)
}

private func door(_ choice: MissionAnswer.Choice, passage: String? = nil) -> WebAnswer {
  WebAnswer(
    leg: 0, questionId: "q", choice: choice, shown: area, pictureMs: 1, passage: passage)
}

@Test func aDoorGoesOutOnlyWithItsOwnPicture() async throws {
  let p = try Phone()
  // The picture it was seen in never went up: the web is not asked, and hears nothing of the answer.
  _ = try await p.look(asking: true, door: false)
  #expect(await p.server.question == nil)
  await p.sender.decided(door(.scan))
  await p.sender.decided(door(.scan, passage: "cantFit"))
  #expect(await p.server.calls == ["map"])

  let q = try Phone()
  _ = try await q.look(asking: true, door: true)
  #expect(await q.server.question == "q")
}

@Test func howAYesEndedComesAfterTheYes() async throws {
  let p = try Phone()
  _ = try await p.look(asking: true, door: true)
  await p.server.refuse(1)
  await p.sender.decided(door(.scan))
  await p.sender.decided(door(.scan, passage: "cantFit"))
  _ = try await p.look(asking: false)
  #expect(await p.server.calls == ["map", "answer", "answer", "cantFit", "map"])
}

@Test func theEndOfAYesIsToldThroughTheLanding() async throws {
  let p = try Phone()
  _ = try await p.look(asking: true, door: true)
  await p.sender.decided(door(.scan))
  await p.server.go(online: false)
  await p.sender.decided(door(.scan, passage: "cantFit"))
  await p.server.go(online: true)
  _ = try await p.look(asking: false, flight: .landing)
  #expect(await p.server.calls == ["map", "answer", "cantFit"])
}
