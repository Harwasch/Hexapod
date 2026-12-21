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
