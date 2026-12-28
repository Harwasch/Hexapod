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
  #expect(BuildStatus.pauseLabel(.phoneFull) == "Paused · iPhone storage full")
  #expect(BuildStatus.pauseLabel(.signIn) == "Paused · sign in")
  #expect(BuildStatus.pauseLabel(.server) == "Paused · server busy")
  let (broken, _) = try presentation(0, failed: true)
  let failure = BuildStatus.of(upload: broken, started: true, offline: false, server: nil)
  #expect(failure.label == "Upload failed" && failure.failed)
  let (stored, _) = try presentation(1, stored: true)
  #expect(BuildStatus.of(upload: stored, started: true, offline: false, server: server("uploading")).label
    == "Uploading 100%")
  let steps = ["aligning": "Aligning photos", "meshing": "Final model", "texturing": "Final model", "ready": "Ready"]
  for (step, label) in steps {
    #expect(BuildStatus.of(upload: stored, started: true, offline: false, server: server(step)).label == label)
  }
  let failures = ["uploading": "Upload failed", "aligning": "Alignment failed", "meshing": "Mesh failed",
    "texturing": "Texturing failed"]
  for (step, label) in failures {
    let status = BuildStatus.of(upload: stored, started: true, offline: false, server: server("failed", failed: step))
    #expect(status.label == label && status.failed)
  }
  #expect(BuildStatus.of(upload: stored, started: true, offline: false, server: server("meshing")).stage == .final)
}

@Test func aBuildsStageShowsItsFractionTimeLeftAndPace() throws {
  func shown(_ tail: String) throws -> BuildStatus {
    let server = try JSONDecoder().decode(ScanProgress.self, from: Data(
      #"{"step":"meshing","fraction":0.1,"updatedAt":"2026-12-28T10:00:00Z","improve":null,\#(tail)}"#.utf8))
    let (stored, _) = try presentation(1, stored: true)
    return BuildStatus.of(upload: stored, started: true, offline: false, server: server)
  }
  let all = #""stages":["aligning","first","final"]"#
  let first = try shown(all + #","stage":"first","stageFraction":0.4,"remainingS":130,"pace":"running""#)
  #expect(first.label == "First model 40% · 3 min left")
  #expect(first.stage == .first && first.fraction == 0.4 && !first.held)
  #expect(first.steps == [.upload, .align, .first, .final])
  let slow = try shown(all + #","stage":"final","stageFraction":0.95,"remainingS":null,"pace":"slow""#)
  #expect(slow.label == "Final model 95% · slow" && slow.held)
  #expect(try shown(all + #","stage":"aligning","stageFraction":0,"pace":"waiting""#).label == "Waiting to start")
  #expect(try shown(all + #","stage":"aligning","stageFraction":0.2,"pace":"restarting""#).label == "Restarting")
  let short = try shown(#""stages":["aligning","final"],"stage":"final","stageFraction":null,"pace":"running""#)
  #expect(short.label == "Final model" && short.steps == [.upload, .align, .final])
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

/// Answers each request with the next status in turn (the last one repeats).
private actor Sequence: APITransport {
  var requests: [URLRequest] = []
  let replies: [(Int, String)]
  init(_ replies: [(Int, String)]) { self.replies = replies }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let (status, body) = replies[min(requests.count, replies.count - 1)]
    requests.append(request)
    return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
  }
}

@Test func everyScanRouteNamesThePhoneSoAPhoneKeyIsNot404() async throws {
  let scene = UUID(), scan = UUID().uuidString
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"))
  let root = try #require(config.sceneRoot)
  let expected = try #require(PhoneHistory.instance(for: root))
  let progress = Recorder(body: #"{"step":"meshing","fraction":0.5,"failedStep":null,"error":null,"improve":null}"#)
  _ = try await SceneHTTP.progress(scanID: scan, sceneID: scene, configuration: config, transport: progress)
  let upload = Recorder(body: "{}")
  try await SceneHTTP.reportUpload(0.4, confirmedBytes: 40, bytesPerSecond: 6_100_000,
    scanID: scan, sceneID: scene, configuration: config, transport: upload)
  let sample = try JSONDecoder().decode([String: Double].self, from: await upload.requests.first!.httpBody!)
  #expect(sample == ["fraction": 0.4, "confirmedBytes": 40, "bytesPerSecond": 6_100_000])
  let options = Recorder(body: #"{"options":[]}"#)
  _ = try await SceneHTTP.improveOptions(scanID: scan, sceneID: scene, configuration: config, transport: options)
  let improve = Recorder(status: 202, body: "{}")
  try await SceneHTTP.improve("detail", focus: nil, scanID: scan, sceneID: scene, configuration: config,
    transport: improve)
  let build = Recorder(body: #"{"id":"\#(scene)","quality":"auto","keepImproving":false}"#)
  _ = try await SceneHTTP.buildAutomatically(scanID: scan, sceneID: scene, configuration: config, transport: build)
  for transport in [progress, upload, options, improve, build] {
    let sent = try #require(await transport.requests.first)
    #expect(sent.value(forHTTPHeaderField: PhoneHistory.header) == expected, "\(sent.url?.path ?? "")")
  }
}

@Test func aServerWithoutTheAutomaticRecipeGetsOneHighBuild() async throws {
  let scene = UUID(), scan = UUID().uuidString
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"))
  let old = Sequence([(422, #"{"detail":"quality required"}"#),
    (200, #"{"id":"\#(scene)","quality":"high","keepImproving":false}"#)])
  let decision = try await SceneHTTP.buildAutomatically(scanID: scan, sceneID: scene, configuration: config,
    transport: old)
  #expect(decision.quality == .high && decision.buildChosen)
  let sent = await old.requests
  #expect(sent.count == 2)
  let first = try #require(try JSONSerialization.jsonObject(with: sent[0].httpBody!) as? [String: Any])
  let second = try #require(try JSONSerialization.jsonObject(with: sent[1].httpBody!) as? [String: Any])
  #expect(first["quality"] == nil)
  #expect(second["quality"] as? String == "high" && second["keepImproving"] as? Bool == false)

  // Only once: a second 422 is a failure, not a loop.
  let stubborn = Sequence([(422, "{}")])
  await #expect(throws: RoomResponseError.self) {
    _ = try await SceneHTTP.buildAutomatically(scanID: scan, sceneID: scene, configuration: config,
      transport: stubborn)
  }
  #expect(await stubborn.requests.count == 2)
  #expect(!AutoBuild.retriesAutomatically(RoomResponseError(status: 422)))
}


@Test func speedLabelUsesDecimalMegabytesAndRoundsTimeUp() {
  #expect(BuildStatus.speedAndTime(rate: 6_100_000, remaining: 915_000_000) == " · 6.1 MB/s · 3 min left")
  #expect(BuildStatus.speedAndTime(rate: 6_100_000, remaining: 1) == " · 6.1 MB/s · 1 s left")
  #expect(BuildStatus.speedAndTime(rate: 0, remaining: 10).isEmpty)
}
