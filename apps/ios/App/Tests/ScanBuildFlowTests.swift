import Foundation
import LiveLink
import Networking
import Testing
import Upload

@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private func presentation(_ progress: Double?, starting: Bool = false, waiting: Bool = false,
  failed: Bool = false, stored: Bool = false) throws -> (UploadPresentation, Bool) {
  guard let progress else { return (UploadPresentation(nil, starting: starting, waiting: waiting), false) }
  var state = try UploadState(name: "Scan", totalBytes: 100)
  if stored { state.storedInCloud = true }
  _ = progress
  if failed { state.lastError = "Upload failed" }
  return (UploadPresentation(state, starting: starting, waiting: waiting), true)
}

private func server(_ step: String, failed: String? = nil) -> ScanProgress {
  try! JSONDecoder().decode(ScanProgress.self, from: Data("""
    {"step":"\(step)","fraction":0.3,"failedStep":\(failed.map { "\"\($0)\"" } ?? "null"),
     "error":null,"updatedAt":"2026-12-25T10:00:00Z","improve":null}
    """.utf8))
}

@Test func stepBarSaysWhatIsHappeningInWords() throws {
  let (preparing, none) = try presentation(nil, starting: true)
  #expect(BuildStatus.of(upload: preparing, started: none, offline: false, server: nil).label == "Preparing")
  #expect(BuildStatus.of(upload: preparing, started: none, offline: true, server: nil).label == "Waiting for network")
  let (moving, started) = try presentation(0, starting: true)
  #expect(BuildStatus.of(upload: moving, started: started, offline: false, server: nil).label == "Uploading 0%")
  let (held, _) = try presentation(0, waiting: true)
  #expect(BuildStatus.of(upload: held, started: true, offline: false, server: nil).label == "Upload paused")
  let (broken, _) = try presentation(0, failed: true)
  let failure = BuildStatus.of(upload: broken, started: true, offline: false, server: nil)
  #expect(failure.label == "Upload failed" && failure.failed)
  let (stored, _) = try presentation(1, stored: true)
  #expect(BuildStatus.of(upload: stored, started: true, offline: false, server: server("uploading")).label
    == "Uploading 100%")
  let steps = ["aligning": "Aligning photos", "meshing": "Building mesh", "texturing": "Texturing", "ready": "Ready"]
  for (step, label) in steps {
    #expect(BuildStatus.of(upload: stored, started: true, offline: false, server: server(step)).label == label)
  }
  let failures = ["uploading": "Upload failed", "aligning": "Alignment failed", "meshing": "Mesh failed",
    "texturing": "Texturing failed"]
  for (step, label) in failures {
    let status = BuildStatus.of(upload: stored, started: true, offline: false, server: server("failed", failed: step))
    #expect(status.label == label && status.failed)
  }
  #expect(BuildStatus.of(upload: stored, started: true, offline: false, server: server("meshing")).stage == .mesh)
}

@Test func decisionsAcceptTheAutomaticRecipeAndOldQualities() throws {
  let scene = UUID()
  func decode(_ tail: String) throws -> SceneDecision {
    try JSONDecoder().decode(SceneDecision.self, from: Data(#"{"id":"\#(scene)","name":"Barn"\#(tail)}"#.utf8))
  }
  let auto = try decode(#","quality":"auto","keepImproving":false"#)
  #expect(auto.quality == nil && auto.buildChosen)
  let high = try decode(#","quality":"high","keepImproving":true"#)
  #expect(high.quality == .high && high.keepImproving && high.buildChosen)
  let job = try decode(#","quality":null,"buildJobId":"\#(UUID())""#)
  #expect(job.buildChosen)
  let open = try decode("")
  #expect(!open.buildChosen && !open.keepImproving)
}

private actor Recorder: APITransport {
  var requests: [URLRequest] = []
  let status: Int
  let body: String
  init(status: Int = 200, body: String) {
    self.status = status
    self.body = body
  }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func automaticBuildOmitsQualityAndImproveSendsTheFocus() async throws {
  let scene = UUID(), scan = UUID().uuidString
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"))
  let build = Recorder(body: #"{"id":"\#(scene)","quality":"auto","keepImproving":false}"#)
  let decision = try await SceneHTTP.buildAutomatically(scanID: scan, sceneID: scene, configuration: config,
    transport: build)
  #expect(decision.buildChosen)
  let sent = try #require(await build.requests.first)
  #expect(sent.url?.path.hasSuffix("/scenes/\(scene.uuidString)/build") == true)
  let body = try #require(try JSONSerialization.jsonObject(with: sent.httpBody!) as? [String: Any])
  #expect(body["quality"] == nil)
  #expect(body["scanId"] as? String == scan)

  let improve = Recorder(status: 202, body: #"{"jobId":"x"}"#)
  try await SceneHTTP.improve("area", focus: ImproveFocus(center: [1, 0, -2], radiusM: 1.5), scanID: scan,
    sceneID: scene, configuration: config, transport: improve)
  let post = try #require(await improve.requests.first)
  #expect(post.url?.path.hasSuffix("/scans/\(scan)/improve") == true)
  let json = try #require(try JSONSerialization.jsonObject(with: post.httpBody!) as? [String: Any])
  #expect(json["option"] as? String == "area")
  #expect((json["focus"] as? [String: Any])?["radiusM"] as? Double == 1.5)
  let plain = Recorder(status: 202, body: "{}")
  try await SceneHTTP.improve("detail", focus: nil, scanID: scan, sceneID: scene, configuration: config,
    transport: plain)
  let none = try #require(try JSONSerialization.jsonObject(with: await plain.requests.first!.httpBody!) as? [String: Any])
  #expect(none["focus"] is NSNull)

  let options = Recorder(body: #"{"options":[{"id":"detail","label":"More detail","usd":[1.5,4],"minutes":12},{"id":"area","label":"Focus area","usd":[2,2],"minutes":8,"needsFocus":true}]}"#)
  let list = try await SceneHTTP.improveOptions(scanID: scan, sceneID: scene, configuration: config, transport: options)
  #expect(list.map(\.price) == ["$1.50–4", "$2"])
  #expect(list.last?.needsFocus == true)
  #expect(await options.requests.first?.httpMethod == "GET")
}

@Test func automaticBuildRetriesOnlyWhenTheRequestNeverLeft() {
  #expect(AutoBuild.retriesAutomatically(URLError(.notConnectedToInternet)))
  #expect(AutoBuild.retriesAutomatically(RoomResponseError(status: 404)))
  #expect(!AutoBuild.retriesAutomatically(URLError(.timedOut)))
  #expect(!AutoBuild.retriesAutomatically(URLError(.networkConnectionLost)))
  #expect(!AutoBuild.retriesAutomatically(RoomResponseError(status: 500)))
}

@Test func uploadProgressIsReportedAtMostEveryTwoSeconds() {
  var reporter = UploadProgressReporter()
  let r1 = reporter.due(fraction: 0.1, now: 0)
  #expect(r1)
  let r2 = reporter.due(fraction: 0.2, now: 1.9)
  #expect(!r2)
  let r3 = reporter.due(fraction: 0.2, now: 2)
  #expect(r3)
  let r4 = reporter.due(fraction: 0.2, now: 10)
  #expect(!r4)
  let r5 = reporter.due(fraction: .nan, now: 20)
  #expect(!r5)
  let r6 = reporter.due(fraction: 1, now: 20)
  #expect(r6)
}

@Test func livePriorityHoldsUploadsOnlyWhileRecording() {
  #expect(LivePriority.held(background: false, recording: true, stream: true))
  // The room can still be up after Stop: the stopped scan's upload must run.
  #expect(!LivePriority.held(background: false, recording: false, stream: true))
  #expect(!LivePriority.held(background: true, recording: true, stream: true))
  #expect(!LivePriority.held(background: false, recording: true, stream: false))
}
