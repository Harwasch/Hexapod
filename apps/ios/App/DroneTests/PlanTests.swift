import DroneKit
import DroneMission
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

private func site() throws -> FlightSite {
  .room(try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: []))
}

private func proposal(
  _ outline: [PlanPoint], id: String = "room", height: Double = 3, question: String? = nil
) -> Data {
  let ring = outline.map { "[\($0.x),\($0.y)]" }.joined(separator: ",")
  let area =
    #"{"id":"\#(id)","name":"Room","source":"spin","outline":[\#(ring)],"error":0.05}"#
  let asked = question.map { "\"\($0)\"" } ?? "null"
  return Data(
    #"{"scan":[\#(question == nil ? area : "")],"avoid":[],"order":[\#(question == nil ? "\"\(id)\"" : "")],"heightLimit":\#(height),"detail":"standard","question":\#(asked)}"#
      .utf8)
}

private let half: [PlanPoint] = [[-1.5, -1.5], [0, -1.5], [0, 1.5], [-1.5, 1.5]]

private actor Wire: MissionWire {
  private(set) var calls = [String]()
  private(set) var bodies = [Data]()
  private let replies: [String: Data]
  private let stuck: Bool
  init(_ replies: [String: Data], stuck: Bool = false) {
    (self.replies, self.stuck) = (replies, stuck)
  }
  func send(_ method: String, path: String, body: Data, seconds: Double) async throws -> Data {
    calls.append(method + " " + path)
    bodies.append(body)
    // Does not listen to cancellation.
    if stuck { await withCheckedContinuation { waiting.append($0) } }
    guard let data = replies[path] else { throw URLError(.notConnectedToInternet) }
    return data
  }
  private var waiting = [CheckedContinuation<Void, Never>]()
  func release() {
    for w in waiting { w.resume() }
    waiting = []
  }
}

private let start = PreviewStart(
  scanId: UUID(), spinScanId: nil, name: "fixture", simulated: true)

private func service(_ wire: Wire, patience: Double = 8) -> MissionService {
  MissionService(start: start, ground: wire, flight: wire, jpeg: { _, _ in nil }, patience: patience)
}

@Test func wordsBecomeAPlanInsideTheRoom() async throws {
  let wire = Wire(["/drone": Data("{}".utf8), "/mission": proposal(half, height: 2)])
  let reply = await service(wire).plan(" just the left half ", site: try site())
  guard case .plan(let plan) = reply else {
    Issue.record("No plan: \(reply)")
    return
  }
  #expect(await wire.calls == ["POST /drone", "POST /mission"])
  #expect(plan.scan.map(\.outline) == [half])
  #expect(plan.height == 2)
  let whole = try site().mayFly
  #expect(plan.draft.mayFly.map(\.proposal) == whole)
  // A proposal. Nobody has confirmed any of it.
  #expect(plan.draft.isConfirmed == false)
}

@Test func aProposalCannotLeaveTheRoom() async throws {
  let hostile = [
    proposal([[-1.5, -1.5], [9, -1.5], [9, 1.5], [-1.5, 1.5]]), proposal(half, id: "next-door"),
    proposal(half, height: 9), Data("{}".utf8), Data("yes".utf8),
  ]
  for data in hostile {
    let wire = Wire(["/drone": Data("{}".utf8), "/mission": data])
    #expect(await service(wire).plan("everything", site: try site()) == .unclear(nil))
  }
  let wire = Wire(["/drone": Data("{}".utf8), "/mission": proposal([], question: "Fly free?")])
  #expect(await service(wire).plan("everything", site: try site()) == .unclear("Which area?"))
}

@Test func planningOfflineOrSlowEndsInTime() async throws {
  #expect(await service(Wire([:])).plan("left", site: try site()) == .unclear(nil))
  #expect(await service(Wire([:])).plan("  ", site: try site()) == .unclear(nil))
  let slow = Wire(["/drone": Data("{}".utf8), "/mission": proposal(half)], stuck: true)
  #expect(await service(slow, patience: 0.2).plan("left", site: try site()) == .unclear(nil))
  await slow.release()
}

@Test func edgesStayInsideAndExclusionsOnlyGrow() throws {
  var place = try site()
  place.avoid = [
    AreaProposal(
      id: "lamp", name: "Lamp", source: .drawn,
      outline: [[1, 1], [1.4, 1], [1.4, 1.4], [1, 1.4]], error: 0.05)
  ]
  var plan = FlightPlan(place)
  let edits = [
    plan.outline(half, source: .drawn), plan.move(0, edge: 1, outward: 0.5),
    plan.move(1, edge: 0, outward: 0.1),
  ]
  #expect(edits == [true, true, true])
  #expect(plan.scan[0].outline[1].x == 0.5)
  let refused = [
    plan.move(0, edge: 1, outward: 5), plan.move(0, edge: 1, outward: .nan),
    plan.move(1, edge: 0, outward: -0.1), plan.move(2, edge: 0, outward: 0.1),
    plan.outline([[0, 0], [9, 0], [0, 9]], source: .walked),
  ]
  #expect(!refused.contains(true))
  plan.raise(-1)
  #expect(plan.height == 2)
  plan.raise(50)
  #expect(plan.height == place.ceiling)
}

@Test func coverNeedsTheWholeOutline() {
  func area(_ ring: [PlanPoint], _ floor: Double? = nil, _ ceiling: Double? = nil) -> AreaProposal {
    AreaProposal(
      id: "a", name: "a", source: .found, outline: ring, error: 0, floor: floor, ceiling: ceiling)
  }
  // A U: both ends of the bar are inside, its middle is not.
  let u = area([[0, 0], [5, 0], [5, 5], [4, 5], [4, 1], [1, 1], [1, 5], [0, 5]])
  #expect(!u.covers(area([[0.2, 3], [4.8, 3], [4.8, 4], [0.2, 4]])))
  #expect(u.covers(area([[0.2, 0.2], [4.8, 0.2], [4.8, 0.8], [0.2, 0.8]])))
  #expect(u.covers(u))
  let low = area([[0, 0], [1, 0], [1, 1], [0, 1]], 0, 1)
  #expect(!low.covers(area([[0, 0], [1, 0], [1, 1], [0, 1]], 0, 2)))
  #expect(!low.covers(area([[0, 0], [1, 0], [1, 1], [0, 1]])))
}

@Test func onlyPlainWordsAnswer() {
  #expect(spokenChoice(" Yes. ") == .scan)
  #expect(spokenChoice("Scan it too") == .scan)
  #expect(spokenChoice("Not now") == .notNow)
  #expect(spokenChoice("Don’t ask") == .dontAsk)
  for words in ["", "yes but not the kitchen", "yesterday", "not yes", "okay then maybe"] {
    #expect(spokenChoice(words) == nil)
  }
}

@Test func theBoardGoesOutAfterItsPictureAndBringsTheAnswer() async throws {
  let area = AreaProposal(
    id: "area-1", name: "Room", source: .found, outline: half, error: 0.1, floor: 1, ceiling: 2)
  let shown = String(decoding: try JSONEncoder().encode(area), as: UTF8.self)
  let path = "/mission/" + start.scanId.uuidString.lowercased()
  let place = try site()
  func board() -> FlightBoard {
    var talk = FlightTalk(FlightPlan(place).draft, halfExtents: testProfile.halfExtents)
    talk.tick(.turn, now: 0)
    return FlightBoard(
      talk, areas: [FoundArea(area: area, kind: .room, coverage: 0, batteryPercent: 3)],
      question: .init(id: "q", target: "area-1", batteryPercent: 3, expiresAt: "2026-01-01T00:00:00Z"))
  }
  for leg in [0, 1] {
    let wire = Wire([
      "/drone": Data(#"{"sensorId":"\#(UUID())"}"#.utf8), "/drone/versions": Data("{}".utf8),
      path: Data(
        #"{"answer":{"leg":0,"questionId":"q","choice":"scan","shown":\#(shown)}}"#.utf8),
    ])
    let sender = PreviewSender(
      start: start, transport: wire, weak: { false }, jpeg: { _, _ in Data([255, 216, 255, 217]) })
    let now = ProcessInfo.processInfo.systemUptime
    let frame = CameraFrame(time: now, width: 2, height: 2, luma: [1, 2, 3, 4], lens: testLens)
    let depth = DepthView(
      time: now, width: 2, height: 2, metres: [1, 1, 1, 1], lens: testLens, camera: testPose,
      relativeError: 0.02)
    let answer = await sender.send(
      frame: frame, depth: depth, pose: estimate(now), telemetry: sample(now, .flying), leg: leg,
      board: board())
    // An answer from an earlier battery is no answer.
    #expect(answer == (leg == 0 ? WebAnswer(leg: 0, questionId: "q", choice: .scan, shown: area) : nil))
    #expect(await wire.calls == ["POST /drone", "POST /drone/versions", "PUT " + path])
    let sent = try #require(await wire.bodies.last)
    let json = try #require(try JSONSerialization.jsonObject(with: sent) as? [String: Any])
    #expect(json["sequence"] as? Int == 0 && json["leg"] as? Int == leg)
  }
}

@Test func onlyKnownAddresses() throws {
  let id = UUID().uuidString.lowercased()
  #expect(PreviewHTTP.limit("POST", "/mission") == 1_000_000)
  #expect(PreviewHTTP.limit("PUT", "/mission/" + id) != nil)
  #expect(PreviewHTTP.limit("POST", "/mission/" + id + "/answer") != nil)
  for (method, path) in [
    ("PUT", "/mission"), ("PUT", "/mission/x"), ("PUT", "/mission/\(id)/answer"),
    ("POST", "/mission/" + id), ("POST", "/mission/x/answer"),
    ("POST", "/mission/\(id)/answer/x"), ("DELETE", "/drone"), ("POST", "/drone/../x"),
  ] { #expect(PreviewHTTP.limit(method, path) == nil) }
}

@Test func aLateReplyCannotChangeThePlan() throws {
  var desk = PlanDesk(try site())
  desk.words = " left half "
  let sent = desk.submit()
  let first = try #require(sent)
  #expect(first.words == "left half")
  let twice = desk.submit()
  #expect(twice == nil)
  var other = FlightPlan(try site())
  let drawn = other.outline(half, source: .drawn)
  #expect(drawn)
  let left = desk.back()
  #expect(left)
  desk.receive(.plan(other), for: first.id)
  let empty = FlightPlan(try site())
  #expect(desk.step == .mission && desk.plan == empty)
  desk.words = "again"
  let resent = desk.submit()
  let second = try #require(resent)
  desk.receive(.plan(other), for: first.id)
  #expect(desk.step == .thinking)
  desk.receive(.unclear(nil), for: second.id)
  #expect(desk.step == .unclear)
  desk.receive(.plan(other), for: second.id)
  #expect(desk.step == .unclear)
  desk.walk()
  for p: PlanPoint in [[-1, -1], [9, -1], [9, 1]] { desk.pass(p) }
  desk.finish()
  #expect(desk.step == .unclear)
  desk.walk()
  for p in half { desk.pass(p) }
  desk.finish()
  #expect(desk.step == .review && desk.plan.scan.first?.source == .walked)
}
