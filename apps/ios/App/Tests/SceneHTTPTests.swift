import Foundation
import LiveLink
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private actor ColdRoom: APITransport {
  let timeoutFirst: Bool
  var calls = 0
  init(timeoutFirst: Bool) { self.timeoutFirst = timeoutFirst }

  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    calls += 1
    let latency: TimeInterval = calls == 1 ? (timeoutFirst ? 200 : 20) : 0.2
    if latency > request.timeoutInterval { throw URLError(.timedOut) }
    return (Data([1]), HTTPURLResponse(url: request.url!, statusCode: 201,
      httpVersion: nil, headerFields: nil)!)
  }
}

@Test(arguments: [false, true]) func coldRoomAndTimeoutFollowedBySuccess(timeoutFirst: Bool) async throws {
  let room = ColdRoom(timeoutFirst: timeoutFirst)
  let request = SceneHTTP.request(URL(string: "https://example.invalid/phone")!, token: "")
  var retries = 0
  var joined = false
  await RoomStartRetry.run(sleep: { _ in retries += 1 }, resolve: {
    try await SceneHTTP.grant(request, expected: 201, transport: room)
  }) { data, _ in joined = data == Data([1]) }
  #expect(joined)
  #expect(retries == (timeoutFirst ? 1 : 0))
  #expect(await room.calls == (timeoutFirst ? 2 : 1))
}

@Test func targetedAdmissionBypassesMatching() throws {
  let root = URL(string: "https://example.invalid/api/v1/scenes")!
  let direct = SceneHTTP.admission(root: root, target: UUID(), token: "")
  #expect(direct.url?.path == "/api/v1/places/phone")
  #expect(direct.httpMethod == "POST")
  #expect(SceneHTTP.admission(root: root, target: nil, token: "").url?.path == "/api/v1/scenes/phone")
}

private func grant(scene: UUID, result: String? = "matched", url: String = "wss://room.invalid",
  suggestion: String = "") throws -> RoomGrant {
  let suggested = suggestion.isEmpty ? "" : #","suggestion":\#(suggestion)"#
  let result = result.map { #","result":"\#($0)""# } ?? ""
  let json = #"{"url":"\#(url)","token":"t","identity":"sensor:s","sceneId":"\#(scene)"\#(result)\#(suggested)}"#
  return try JSONDecoder().decode(RoomGrant.self, from: Data(json.utf8))
}

@Test func targetedGrantPublishesOnlyToTheNamedPlace() throws {
  let target = UUID(), other = UUID()
  let accepts: (String) -> Bool = { $0.hasPrefix("wss://") }
  #expect(try PlaceAdmission.afterAdmission(grant(scene: target), target: target, acceptsRoom: accepts) == .publish)
  let wrong = [
    try grant(scene: other), try grant(scene: target, result: "pending"),
    try grant(scene: target, suggestion: #"{"sceneId":"\#(other)","thumbnail":"AQ=="}"#),
    try grant(scene: target, url: "ws://room.invalid"),
  ]
  for reply in wrong {
    #expect(throws: RoomLocalError.self) {
      try PlaceAdmission.afterAdmission(reply, target: target, acceptsRoom: accepts)
    }
  }
  #expect(try PlaceAdmission.afterAdmission(grant(scene: other, result: "pending"), target: nil,
    acceptsRoom: accepts) == .match)
  #expect(try PlaceAdmission.afterAdmission(grant(scene: other), target: nil, acceptsRoom: accepts) == .publish)
  #expect(throws: RoomLocalError.self) {
    try PlaceAdmission.publishable(grant(scene: other, result: "pending"), acceptsRoom: accepts)
  }
}

private actor MatchServer: APITransport {
  let place = UUID(), provisional = UUID()
  let outcome: String?
  var bodies: [[String: Any]] = []
  var instances: [String?] = []
  init(outcome: String?) { self.outcome = outcome }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = try #require(request.url)
    #expect(url.path.hasSuffix("/match"))
    instances.append(request.value(forHTTPHeaderField: PhoneHistory.header))
    let body = try #require(try JSONSerialization.jsonObject(with: request.httpBody!) as? [String: Any])
    bodies.append(body)
    let json: String
    if let choice = body["choice"] as? String {
      let scene = choice == "new" ? provisional : place
      json = #"{"url":"wss://r","token":"t","identity":"sensor:s","sceneId":"\#(scene)","result":"confirmed"}"#
    } else {
      let label = outcome.map { #","outcome":"\#($0)","confidence":0.4"# } ?? ""
      json = #"{"url":"wss://r","token":"t","identity":"sensor:s","sceneId":"\#(provisional)","result":"pending","suggestion":{"sceneId":"\#(place)","thumbnail":"AQ==","overlay":"Ag=="\#(label)}}"#
    }
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
  var choices: [String?] { bodies.map { $0["choice"] as? String } }
}

@Test(arguments: [true, false]) func weakMatchAsksAndKeepsTheAnswer(join: Bool) async throws {
  let server = MatchServer(outcome: "ask")
  var initial = SceneHTTP.request(URL(string: "https://example.invalid/api/v1/scenes/phone")!, token: "k")
  initial.setValue("device-1", forHTTPHeaderField: PhoneHistory.header)
  var evidence = PlaceRequest(location: nil)
  var offers: [PlaceOffer] = []
  let final = try await PlaceAdmission.match(initial, scanID: UUID(), evidence: &evidence,
    transport: server) { suggestion in
    offers.append(PlaceAdmission.offer(suggestion, automatic: true, local: Data([9])))
    return join
  }
  #expect(final.sceneId == (join ? server.place : server.provisional))
  #expect(await server.choices == [nil, join ? server.place.uuidString : "new"])
  // Every request of this scan names the same phone.
  #expect(await server.instances == ["device-1", "device-1"])
  #expect(offers == [PlaceOffer(thumbnail: Data([1]), overlay: Data([2]), autoJoin: nil)])
}

@Test func onlyStrongMatchesJoinOnTheirOwn() throws {
  let place = UUID()
  func suggestion(_ outcome: String?, overlay: Data? = nil) -> PlaceSuggestion {
    PlaceSuggestion(sceneId: place, thumbnail: Data([1]), overlay: overlay, confidence: nil, outcome: outcome)
  }
  #expect(PlaceAdmission.offer(suggestion("join"), automatic: true, local: nil).autoJoin
    == PlaceAdmission.autoJoinSeconds)
  #expect(PlaceAdmission.offer(suggestion("join"), automatic: false, local: nil).autoJoin == nil)
  #expect(PlaceAdmission.offer(suggestion("ask"), automatic: true, local: nil).autoJoin == nil)
  #expect(PlaceAdmission.offer(suggestion(nil), automatic: true, local: nil).autoJoin == nil)
  // Without a server overlay, the scan's own first view is drawn over the place.
  #expect(PlaceAdmission.offer(suggestion("ask"), automatic: true, local: Data([7])).overlay == Data([7]))
  #expect(PlaceAdmission.offer(suggestion("ask", overlay: Data([3])), automatic: true, local: Data([7])).overlay
    == Data([3]))
}

private actor HistoryPages: APITransport {
  let scan = UUID(), scene = UUID()
  var pages = 0
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = try #require(request.url)
    #expect(url.path == "/api/v1/places/phone/history")
    #expect(request.value(forHTTPHeaderField: PhoneHistory.header) != nil)
    let body = try #require(try JSONSerialization.jsonObject(with: request.httpBody!) as? [String: Any])
    #expect(body["scanIds"] as? [String] == [scan.uuidString])
    let json: String
    if pages == 0 {
      #expect(body["cursor"] == nil)
      json = #"{"scans":[{"scanId":"\#(scan)","placeId":"\#(scene)","startedAt":"2026-12-20T13:10:33.521Z"}],"nextCursor":"next"}"#
    } else {
      #expect(body["cursor"] as? String == "next")
      json = #"{"scans":[{"captureId":"\#(UUID())","startedAt":"2026-12-19T12:00:00Z"}],"nextCursor":null}"#
    }
    pages += 1
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func phoneHistoryIsScopedAndFollowsEveryPage() async throws {
  let transport = HistoryPages()
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent("Captures/" + transport.scan.uuidString)
  let rows = [CaptureRow(LocalCapture(directory: folder, upload: nil))]
  let visits = try await PhoneHistory.fetch(configuration: config, local: rows,
    client: APIClient(transport: transport), instanceID: UUID().uuidString)
  #expect(visits.count == 2)
  #expect(visits.first?.placeId == transport.scene)
  #expect(visits.last?.captureId != nil)
}

private actor StopBeforeAdmission: APITransport {
  let scene = UUID()
  var calls = 0
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = try #require(request.url)
    #expect(request.httpMethod == "POST")
    if calls == 2 {
      #expect(url.path.hasSuffix("/build"))
      let body = try #require(try JSONSerialization.jsonObject(with: request.httpBody!) as? [String: Any])
      #expect(body["quality"] as? String == "fast")
      #expect(body["keepImproving"] as? Bool == false)
    } else { #expect(url.path.hasSuffix("/stop")) }
    calls += 1
    let json = #"{"id":"\#(scene)","name":"Barn","keepImproving":false}"#
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: calls == 1 ? 404 : 200,
      httpVersion: nil, headerFields: nil)!)
  }
}

@Test(arguments: [true, false]) func lateAdmissionOnlySubmitsBuildForExplicitFast(fast: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/" + UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  try Data([1]).write(to: folder.appendingPathComponent("manifest.json"))
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"))
  let transport = StopBeforeAdmission()
  await SceneHTTP.finishRoom(folder, configuration: config, fast: fast, transport: transport, sleep: { _ in })
  #expect(await transport.calls == (fast ? 3 : 2))
  #expect(ScanVisit.read(folder)?.sceneID == transport.scene)
}

@Test func fastIsAcceptedLocallyAndReconciledOnlyForRealScans() {
  #expect(QualityRoute.of(ScanBuild(), fixture: false, simulated: false, uiTest: false) == .local(reconcile: true))
  #expect(QualityRoute.of(ScanBuild(), fixture: false, simulated: true, uiTest: false) == .local(reconcile: false))
  #expect(QualityRoute.of(ScanBuild(), fixture: false, simulated: false, uiTest: true) == .local(reconcile: false))
  #expect(QualityRoute.of(ScanBuild(quality: .high, keepImproving: false), fixture: false, simulated: false,
    uiTest: false) == .cloud)
  #expect(QualityRoute.of(ScanBuild(), fixture: true, simulated: false, uiTest: false) == .fixture)
}
