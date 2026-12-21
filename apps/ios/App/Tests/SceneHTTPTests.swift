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

@Test func recordingAndSaveNeverJoinTheRoomTask() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let source = try String(contentsOf: app.appendingPathComponent("SharedSessionRecorder.swift"), encoding: .utf8)
  let recording = try #require(source.range(of: "onPhase?(.recording"))
  let preview = try #require(source.range(of: "RoomPublisher.start"))
  #expect(recording.lowerBound < preview.lowerBound)
  #expect(!source.contains("previewTask?.value"))
  let publisher = try String(contentsOf: app.appendingPathComponent("RoomPublisher.swift"), encoding: .utf8)
  #expect(publisher.contains("return Task.detached"))
  #expect(publisher.contains("SceneHTTP.grant("))
}

@Test func targetedAdmissionBypassesMatching() throws {
  let root = URL(string: "https://example.invalid/api/v1/scenes")!
  let direct = SceneHTTP.admission(root: root, target: UUID(), token: "")
  #expect(direct.url?.path == "/api/v1/places/phone")
  #expect(direct.httpMethod == "POST")
  #expect(SceneHTTP.admission(root: root, target: nil, token: "").url?.path == "/api/v1/scenes/phone")
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let publisher = try String(contentsOf: app.appendingPathComponent("RoomPublisher.swift"), encoding: .utf8)
  #expect(publisher.contains("burst.start(scanID, placeID: target)"))
  #expect(publisher.contains("guard final.sceneId == target"))
  #expect(publisher.contains("else if final.result == \"pending\""))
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

@Test func modelStopReleasesCameraAfterShutterAndSendsStopOutsideArchive() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let source = try String(contentsOf: app.appendingPathComponent("SharedSessionRecorder.swift"), encoding: .utf8)
  let drain = try #require(source.range(of: "await scan.drainShutter()"))
  let pause = try #require(source.range(of: "pauseModelCamera?()"))
  #expect(drain.lowerBound < pause.lowerBound)
  #expect(source.contains("SceneHTTP.finishRoom"))
  #expect(source.contains("defer { background.end() }"))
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

@Test func fastAlsoReconcilesWhenStopBeatsAColdAdmission() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let sheet = try String(contentsOf: app.appendingPathComponent("ScanQualitySheet.swift"), encoding: .utf8)
  let fast = try #require(sheet.range(of: "if build == ScanBuild()"))
  let local = try #require(sheet[fast.upperBound...].range(of: "accept(build)"))
  let remote = try #require(sheet[fast.upperBound...].range(of: "SceneHTTP.finishRoom("))
  #expect(local.lowerBound < remote.lowerBound)
}
