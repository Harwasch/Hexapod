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
  await RoomStartRetry.run(retry: SceneHTTP.roomRetry, sleep: { _ in retries += 1 }, resolve: {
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
  #expect(try PlaceAdmission.afterAdmission(grant(scene: target, result: "pending"),
    target: target, acceptsRoom: accepts) == .match)
  #expect(throws: RoomLocalError.self) {
    try PlaceAdmission.publishable(grant(scene: other), target: target, acceptsRoom: accepts)
  }
  let wrong = [
    try grant(scene: other),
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
      // The automatic build: the server picks the recipe.
      #expect(body["quality"] == nil)
      #expect(body["scanId"] as? String != nil)
    } else { #expect(url.path.hasSuffix("/stop")) }
    calls += 1
    let json = #"{"id":"\#(scene)","name":"Barn","keepImproving":false}"#
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: calls == 1 ? 404 : 200,
      httpVersion: nil, headerFields: nil)!)
  }
}

@Test(arguments: [true, false]) func lateAdmissionSubmitsTheAutomaticBuildOnlyWhenAsked(fast: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("Captures/" + UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  try Data([1]).write(to: folder.appendingPathComponent("manifest.json"))
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"))
  let transport = StopBeforeAdmission()
  let built = await SceneHTTP.finishRoom(folder, configuration: config, build: fast, transport: transport,
    sleep: { _ in })
  #expect(built == fast)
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

final class MemoryInstances: PhoneInstanceStore, @unchecked Sendable {
  private let lock = NSLock()
  var values: [String: String] = [:]
  var writable = true
  func read(_ account: String) -> String? { lock.withLock { values[account] } }
  func write(_ value: String, for account: String) -> Bool {
    lock.withLock {
      guard writable else { return false }
      values[account] = value
      return true
    }
  }
}

private actor Recorder: APITransport {
  var requests: [URLRequest] = []
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    return (Data(), HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func onePhoneIsOneStableSensorAcrossAdmissionAndUpload() async throws {
  let store = MemoryInstances()
  let phone = PhoneInstance(store: store)
  let root = URL(string: "https://api.example.invalid/api/v1/scenes")!
  let first = SceneHTTP.admission(root: root, target: nil, token: "k", phone: phone)
  let id = try #require(first.value(forHTTPHeaderField: PhoneHistory.header))
  #expect(UUID(uuidString: id) != nil)
  #expect(store.values.values.contains(id))
  // A relaunch reads the same Keychain value.
  let relaunched = PhoneInstance(store: store)
  #expect(SceneHTTP.admission(root: root, target: UUID(), token: "k", phone: relaunched)
    .value(forHTTPHeaderField: PhoneHistory.header) == id)
  let recorder = Recorder()
  let upload = PhoneHistory.UploadTransport(inner: recorder, phone: relaunched)
  let capture = UUID(), file = UUID()
  let api = "https://api.example.invalid/api/v1/captures/"
  // Every bundle control request carries the id: the API refuses them from
  // any other installation once the bundle is bound.
  let controls: [(String, String)] = [
    ("PUT", "bundles/\(UUID())"), ("PUT", "\(capture)/bundle-upload"),
    ("POST", "\(capture)/files/\(file)/parts"), ("POST", "\(capture)/files/\(file)/complete"),
    ("POST", "\(capture)/process-bundle"), ("GET", "\(capture)"),
  ]
  for (method, path) in controls {
    var control = URLRequest(url: URL(string: api + path)!)
    control.httpMethod = method
    control.setValue("Bearer k", forHTTPHeaderField: "Authorization")
    _ = try await upload.data(for: control)
  }
  // A signed part URL can share the captures/ prefix; it never has a bearer.
  var part = URLRequest(url: URL(string: "https://storage.example.invalid/captures/\(capture)/capture.hexcap?sig=1")!)
  part.httpMethod = "PUT"
  _ = try await upload.data(for: part)
  let sent = await recorder.requests
  for request in sent.prefix(controls.count) {
    #expect(request.value(forHTTPHeaderField: PhoneHistory.header) == id)
  }
  // Signed storage parts never carry the phone id.
  #expect(sent.last?.value(forHTTPHeaderField: PhoneHistory.header) == nil)
  // A refused Keychain still yields one id for the whole run, never one per request.
  let locked = MemoryInstances()
  locked.writable = false
  let memoryOnly = PhoneInstance(store: locked)
  #expect(memoryOnly.id(for: root) == memoryOnly.id(for: root))
  #expect(PhoneInstance(store: store).id(for: URL(string: "http://api.example.invalid")!) == nil)
}

@Test func unregisteredVisitKeepsVideoWithoutPublishingLocalGeometry() throws {
  let place = UUID()
  #expect(try !grant(scene: place, result: "unregistered").publishesGeometry)
  #expect(try grant(scene: place, result: "confirmed").publishesGeometry)
  #expect(try grant(scene: place, result: "new").publishesGeometry)
}

@Test func coldSignalingCanOutlastThreeFastSDKFailures() async {
  struct SignalingError: Error {}
  var attempts = 0, grants = 0
  var waits = Duration.zero
  await RoomStartRetry.run(retry: SceneHTTP.roomRetry, sleep: { waits += $0 }, resolve: {
    grants += 1
    return grants
  }) { grant, _ in
    attempts += 1
    #expect(grant == attempts)
    if waits < .seconds(10) { throw SignalingError() }
  }
  #expect(waits >= .seconds(10))
  #expect(attempts == 6)
}

@Test func coldSignalingBudgetExpiresAndResetsOnlyAfterAHealthyJoin() {
  struct SignalingError: Error {}
  var retry = SceneHTTP.roomRetry
  let start = ContinuousClock.now
  #expect(retry.next(error: SignalingError(), now: start) == .milliseconds(500))
  retry.connected(for: .seconds(29))
  #expect(retry.next(error: SignalingError(), now: start + .milliseconds(59900)) == .milliseconds(100))
  #expect(retry.next(error: SignalingError(), now: start + .seconds(60)) == nil)
  retry.connected(for: .seconds(30))
  #expect(retry.next(error: SignalingError(), now: start + .seconds(61)) == .milliseconds(500))
  #expect(retry.next(error: RoomResponseError(status: 401)) == nil)
  #expect(retry.next(error: RoomLocalError.invalidGrant) == nil)
  #expect(retry.next(error: CancellationError()) == nil)
}

@Test func onlyAnAuthorizedPendingRevisitMayStreamLocalPairs() throws {
  let scene = UUID()
  let json = #"{"url":"wss://r","token":"t","identity":"preview:s","sceneId":"\#(scene)","result":"pending"}"#
  let pending = try JSONDecoder().decode(RoomGrant.self, from: Data(json.utf8))
  #expect(try PlaceAdmission.afterAdmission(pending, target: scene, acceptsRoom: { _ in true }) == .preview)
  #expect(try PlaceAdmission.afterAdmission(pending, target: nil, acceptsRoom: { _ in true }) == .match)
  #expect(!pending.publishesGeometry)
  #expect(throws: RoomLocalError.self) {
    try PlaceAdmission.publishable(pending, target: scene, acceptsRoom: { _ in true })
  }
}

@Test func onlyAFinalOriginCanReuseTheLocalFirstExposure() throws {
  let place = UUID()
  #expect(try grant(scene: place, result: "new").canReuseOpening)
  for result in ["pending", "unregistered", "confirmed", "approximate", "relocalized"] {
    #expect(try !grant(scene: place, result: result).canReuseOpening)
  }
}
