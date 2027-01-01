import Foundation
import Globe
import Testing
import Upload

@testable import AppSupport

@Test @MainActor func queueRefreshShowsPausedProgressUntilTheNextAcknowledgement() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let capture = LocalCapture(directory: root.appendingPathComponent("Captures/scan"), upload: nil)
  try FileManager.default.createDirectory(at: capture.uploadDirectory, withIntermediateDirectories: true)
  let url = capture.uploadDirectory.appendingPathComponent("upload.json")
  var upload = try UploadState(name: "Scan", totalBytes: 16 * 1024 * 1024)
  upload.partSize = 8 * 1024 * 1024
  try upload.acknowledge(part: 1, etag: "first")
  upload.lastError = "Upload needs retry"
  try upload.save(to: url)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  await queue.refresh(capture)
  let paused = try #require(queue.states[capture.id])
  #expect(CaptureStatus.label(upload: paused, remote: nil, unavailable: false) == "Paused · 50%")
  #expect(paused.progressLabel == "50%")
  #expect(queue.issues[capture.id] == "Retry upload")
  try upload.acknowledge(part: 2, etag: "second")
  try upload.save(to: url)
  await queue.refresh(capture)
  #expect(queue.issues[capture.id] == nil)
  #expect(queue.states[capture.id]?.transferLabel == "Uploading 100%")
}

@Test func storedUploadMapsToCloudCheckAndRefineWaitsForCompletion() throws {
  var upload = try UploadState(name: "Scan", totalBytes: 100)
  upload.captureID = UUID().uuidString
  #expect(!CaptureStatus.refineVisible(upload: upload, remote: nil))
  upload.storedInCloud = true
  let stored = try JSONDecoder().decode(
    CatalogCaptureState.self, from: Data("{\"status\":\"not-started\",\"jobs\":[]}".utf8))
  #expect(CaptureStatus.label(upload: upload, remote: stored, unavailable: false) == "Stored in cloud")
  #expect(UploadPresentation(upload, starting: false, waiting: false).phase == .stored)
  #expect(CaptureStatus.refineVisible(upload: upload, remote: stored))
  #expect(CaptureStatus.refineEnabled(upload: upload, remote: stored, unavailable: false))
  #expect(!CaptureStatus.refineEnabled(upload: upload, remote: stored, unavailable: true))
  let local = LocalCapture(directory: URL(fileURLWithPath: "/fixture"), upload: upload)
  #expect(local.status == "Stored in cloud")
  for status in ["not-started", "in-progress"] {
    let running = try JSONDecoder().decode(
      CatalogCaptureState.self,
      from: Data("{\"status\":\"not-started\",\"jobs\":[{\"status\":\"\(status)\",\"createdAt\":\"2026\",\"steps\":[]}]}".utf8))
    #expect(CaptureStatus.refineVisible(upload: upload, remote: running))
    #expect(!CaptureStatus.refineEnabled(upload: upload, remote: running, unavailable: false))
    #expect(CaptureStatus.label(upload: upload, remote: running, unavailable: false) == "Processing")
  }
  upload.jobID = UUID().uuidString
  #expect(!CaptureStatus.refineEnabled(upload: upload, remote: nil, unavailable: false))
  let training = try JSONDecoder().decode(
    CatalogCaptureState.self,
    from: Data("{\"status\":\"in-progress\",\"jobs\":[{\"status\":\"in-progress\",\"createdAt\":\"2026\",\"steps\":[{\"stageId\":\"train\",\"status\":\"in-progress\",\"ordinal\":1,\"metrics\":{}}]}]}".utf8))
  #expect(CaptureStatus.label(upload: upload, remote: training, unavailable: false) == "Training")
  #expect(!CaptureStatus.refineEnabled(upload: upload, remote: training, unavailable: false))
  let ready = try JSONDecoder().decode(
    CatalogCaptureState.self, from: Data("{\"status\":\"complete\",\"jobs\":[]}".utf8))
  #expect(!CaptureStatus.refineVisible(upload: upload, remote: ready))
}

@Test func uploadPercentageNeverClaimsTrainingOrQueuesUnknownServerState() throws {
  #expect(CaptureStatus.label(upload: nil, remote: nil, unavailable: false) == "Connecting…")
  var upload = try UploadState(name: "Scan", totalBytes: 100)
  upload.partSize = 100
  #expect(CaptureStatus.label(upload: upload, remote: nil, unavailable: false) == "Uploading 0%")
  upload.completed = try JSONDecoder().decode(
    [CompletedPart].self, from: Data("[{\"partNumber\":1,\"etag\":\"fixture\"}]".utf8))
  #expect(CaptureStatus.label(upload: upload, remote: nil, unavailable: false) == "Uploading 100%")
  upload.jobID = UUID().uuidString
  #expect(CaptureStatus.label(upload: upload, remote: nil, unavailable: false) == "Connecting…")
  let ready = try JSONDecoder().decode(
    CatalogCaptureState.self, from: Data("{\"status\":\"complete\",\"siteId\":null}".utf8))
  #expect(CaptureStatus.label(upload: upload, remote: ready, unavailable: false) == "Ready")
  #expect(
    CaptureStatus.label(upload: upload, remote: ready, unavailable: true)
      == "Connection unavailable")
}

@Test func trainedScanRouteRequiresServerReadyAndUsesServerSite() throws {
  var upload = try UploadState(name: "Scan", totalBytes: 100)
  let scan = UUID()
  let site = UUID()
  upload.captureID = scan.uuidString
  upload.jobID = UUID().uuidString
  for status in ["created", "processing", "error", "complete"] {
    let remote = try JSONDecoder().decode(
      CatalogCaptureState.self,
      from: Data("{\"status\":\"\(status)\",\"siteId\":\"\(site)\"}".utf8))
    #expect(
      CaptureStatus.trainedRoute(upload: upload, remote: remote)
        == (status == "complete" ? GlobeRoute(siteID: site, scanID: scan) : nil))
  }
  #expect(CaptureStatus.trainedRoute(upload: upload, remote: nil) == nil)
}

@Test func failedCloudRefinementCanBeRequestedAgain() throws {
  var upload = try UploadState(name: "Scan", totalBytes: 100)
  upload.captureID = UUID().uuidString
  upload.storedInCloud = true
  upload.jobID = UUID().uuidString
  for status in ["error", "cancelled"] {
    let remote = try JSONDecoder().decode(
      CatalogCaptureState.self,
      from: Data("{\"status\":\"not-started\",\"jobs\":[{\"status\":\"\(status)\",\"createdAt\":\"2026\",\"steps\":[]}]}".utf8))
    #expect(CaptureStatus.refineEnabled(upload: upload, remote: remote, unavailable: false))
  }
}

@Test func transferIndicatorUsesAcknowledgementsDuringRetryAndWaitsForStorage() throws {
  var upload = try UploadState(name: "Model", totalBytes: 1_045_093_376)
  upload.partSize = 8 * 1024 * 1024
  for part in 1...17 { try upload.acknowledge(part: part, etag: "etag") }
  upload.lastError = "Upload failed"
  let failed = UploadPresentation(upload, starting: false, waiting: false)
  #expect(failed.phase == .failed && failed.canRetry)
  let retry = UploadPresentation(upload, starting: true, waiting: false)
  #expect(retry.phase == .uploading && !retry.canRetry)
  #expect(retry.percent == "14%")
  try upload.acknowledge(part: 18, etag: "etag")
  let paused = UploadPresentation(upload, starting: false, waiting: true)
  #expect(paused.phase == .paused && paused.canRetry)
  #expect(paused.percent == "14%" && paused.progress > retry.progress)
  let active = UploadPresentation(upload, starting: false, waiting: false)
  #expect(active.phase == .uploading && !active.canRetry)
  #expect(active.progress == paused.progress)
  upload.storedInCloud = true
  let stored = UploadPresentation(upload, starting: false, waiting: true)
  #expect(stored.phase == .stored && !stored.canRetry)
  let fresh = UploadPresentation(nil, starting: true, waiting: false)
  #expect(fresh.phase == .uploading && fresh.percent == "0%")
}

@Test func captureScreensUseTheSameIndicatorAndKeepDiagnosticsSeparateFromMedia() throws {
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let home = try String(contentsOf: app.appendingPathComponent("HomeScreen.swift"), encoding: .utf8)
  let place = try String(contentsOf: app.appendingPathComponent("PlaceScreen.swift"), encoding: .utf8)
  for screen in [home, place] {
    #expect(screen.components(separatedBy: "UploadIndicator(upload:").count == 2)
  }
  #expect(home.contains("if upload.canRetry"))
  #expect(!home.contains("Button(\"Retry upload\""))
  #expect(!home.contains("capture.local.upload?.lastError"))
  #expect(home.contains("ShareLink(item: log)"))
  #expect(home.contains("UploadDiagnostics.file(in: capture.local.uploadDirectory)"))
  #expect(home.contains("ShareLink(item: capture.video)"))
}

private struct WaitingUpload: FixtureCaptureServing {
  let started = AsyncStream<Void>.makeStream()
  let release = AsyncStream<Void>.makeStream()

  func store(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async throws -> UploadState {
    started.continuation.yield()
    for await _ in release.stream { break }
    throw URLError(.timedOut)
  }
  func refine(_ capture: LocalCapture) throws -> UploadState { throw UploadError.invalidState }
  func status(_ capture: LocalCapture) throws -> CatalogCaptureState { throw UploadError.invalidState }
}

@Test @MainActor func retryShowsProgressBeforeTheFirstResponseAndBlocksDeletion() async throws {
  var upload = try UploadState(name: "Scan", totalBytes: 16 * 1024 * 1024)
  upload.partSize = 8 * 1024 * 1024
  try upload.acknowledge(part: 1, etag: "one")
  upload.lastError = "Upload failed"
  // The queue saves its back-off beside the scan, which a later run must not find.
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let capture = LocalCapture(directory: root.appendingPathComponent("Captures/fixture"), upload: upload)
  let api = WaitingUpload()
  let queue = CaptureUploadQueue(fixtureAPI: api)
  let attempt = Task { await queue.enqueue(capture) }
  for await _ in api.started.stream { break }
  let retry = queue.presentation(for: capture, backgrounded: false)
  #expect(retry.phase == .uploading && retry.percent == "50%" && !retry.canRetry)
  #expect(!queue.canDelete(capture))
  #expect(queue.presentation(for: capture, backgrounded: true).phase == .paused)
  api.release.continuation.finish()
  await attempt.value
  #expect(queue.presentation(for: capture, backgrounded: false).canRetry)
}

@Test @MainActor func restoredProgressCannotBeMaskedByAnOlderQueueSnapshot() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  var state = try UploadState(name: "Model", totalBytes: 519_284_736)
  state.partSize = 8 * 1024 * 1024
  let api = URL(string: "https://api.example.test/api/v1")!
  state.apiBase = api.absoluteString
  let directory = root.appendingPathComponent("Captures/scan")
  let original = LocalCapture(directory: directory, upload: state)
  try FileManager.default.createDirectory(at: original.uploadDirectory, withIntermediateDirectories: true)
  let file = original.uploadDirectory.appendingPathComponent("upload.json")
  try state.save(to: file)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  let uploader = try BundleUploader(directory: original.uploadDirectory, apiBase: api, token: { "" })
  queue.attach(uploader, to: original)
  await queue.refresh(original)
  #expect(queue.presentation(for: original, backgrounded: false).percent == "0%")
  for part in 1...62 {
    try state.acknowledge(part: part, etag: "part-\(part)")
    let fresh = LocalCapture(directory: directory, upload: state)
    #expect(queue.presentation(for: fresh, backgrounded: false).progress == state.progress)
    if part == 1 || part == 32 || part == 62 {
      try state.save(to: file)
      await queue.refresh(original, reconcile: true)
      #expect(queue.presentation(for: original, backgrounded: false).progress == state.progress)
    }
  }
  state.storedInCloud = true
  let stored = LocalCapture(directory: directory, upload: state)
  #expect(queue.presentation(for: stored, backgrounded: false).phase == .stored)
  try state.save(to: file)
  await queue.refresh(original, reconcile: true)
  #expect(queue.presentation(for: original, backgrounded: false).phase == .stored)
}

@Test func exportedScanDiagnosticsCarryFailedStartAndStayOutsideTheBundle() throws {
  let name = UUID().uuidString
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(name)
  let defaults = try #require(UserDefaults(suiteName: name))
  defer {
    defaults.removePersistentDomain(forName: name)
    try? FileManager.default.removeItem(at: root)
  }
  let scan = LocalCapture(directory: root.appendingPathComponent("Captures/model"), upload: nil)
  ModelDiagnostics.failure(ScanReadiness.waitingForMesh, defaults: defaults)
  var report = ModelDiagnostics()
  report.record(.accepted)
  report.record(.blur)
  report.record(.blur)
  try report.export(for: scan.directory, defaults: defaults)
  UploadDiagnostics.record(UploadError.missingETag, in: scan.uploadDirectory, captureID: scan.id,
    phase: .parts)
  let lines = try Data(contentsOf: UploadDiagnostics.file(in: scan.uploadDirectory)).split(separator: 10)
  #expect(lines.count == 2)
  let saved = try JSONDecoder().decode(ModelDiagnostics.self, from: lines[0])
  #expect(saved.accepted == 1 && saved.rejected == ["blur": 2])
  #expect(saved.previousFailure == "waitingForMesh")
  #expect(!FileManager.default.fileExists(atPath: scan.directory.path))
}

#if os(iOS)
  import Observation

  @Test(.tags(.appleOnly)) @MainActor func uploadRingObservesReconciledProgress() async throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let scan = LocalCapture(directory: root.appendingPathComponent("Captures/model"), upload: nil)
    try FileManager.default.createDirectory(at: scan.uploadDirectory, withIntermediateDirectories: true)
    let queue = CaptureUploadQueue(fixtureAPI: nil)
    let changes = AsyncStream<Void>.makeStream()
    let initial = withObservationTracking {
      queue.presentation(for: scan, backgrounded: false)
    } onChange: { changes.continuation.yield() }
    #expect(initial.percent == "0%")
    var state = try UploadState(name: "Model", totalBytes: 519_284_736)
    state.partSize = 8 * 1024 * 1024
    try state.acknowledge(part: 1, etag: "one")
    try state.save(to: scan.uploadDirectory.appendingPathComponent("upload.json"))
    await queue.refresh(scan, reconcile: true)
    changes.continuation.finish()
    var events = changes.stream.makeAsyncIterator()
    #expect(await events.next() != nil)
    #expect(queue.presentation(for: scan, backgrounded: false).percent == "2%")
  }
#endif

@Test func onlyPublishedNativeModelOpensEvenWithVideoAndCachedSplat() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/model")
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  try Data().write(to: directory.appendingPathComponent("rgb.mov"))
  var upload = try UploadState(name: "Model", totalBytes: 10)
  let id = UUID()
  upload.captureID = id.uuidString
  upload.storedInCloud = true
  let local = LocalCapture(directory: directory, upload: upload)
  #expect(local.canTrainSplat)
  try Data().write(to: directory.appendingPathComponent("stills.json"))
  #expect(local.hasVideo && !local.canTrainSplat)
  try CloudSplatRecord(siteID: UUID(), scanID: UUID()).save(for: local)
  let base = URL(string: "https://example.invalid/api/v1")
  for (status, kind, key, ready) in [
    ("in-progress", "mesh", "model.glb", false), ("complete", "mesh", "lod0.glb", false),
    ("complete", "splat", "model.glb", false), ("complete", "mesh", "model.glb", true),
  ] {
    let json = """
      {"status":"complete","jobs":[{"recipe":"model-reconstruct","status":"\(status)",
        "createdAt":"2026","steps":[{"stageId":"mesh","status":"complete","ordinal":2,"metrics":{},
        "artifacts":[{"kind":"\(kind)","storageKey":"runs/job/mesh/\(key)"}]}]}]}
      """
    let remote = try JSONDecoder().decode(CatalogCaptureState.self, from: Data(json.utf8))
    let source = ViewerSource(capture: local, api: base, remote: remote, fixture: false)
    #expect((source != nil) == ready)
    #expect((remote.modelProgress?.percent == 100) == ready)
    if ready {
      #expect(source?.format == .model)
      #expect(source?.download.path == "/api/v1/captures/\(id.uuidString)/model.glb")
      #expect(ViewerSource(capture: local, api: base, remote: remote, fixture: true) == nil)
      let published = try #require(source)
      let files = ScanSidecars(capture: directory)
      try FileManager.default.createDirectory(at: files.directory, withIntermediateDirectories: true)
      let asset = published.cached(in: files)
      try Data([1]).write(to: asset)
      #expect(ViewerSource(capture: local, api: base, remote: nil, fixture: false) == nil)
      try published.rememberModel(in: files)
      let offline = ViewerSource(capture: local, api: base, remote: nil, fixture: false)
      #expect(offline?.cached(in: files) == asset)
      try FileManager.default.removeItem(at: asset)
      #expect(ViewerSource(capture: local, api: base, remote: nil, fixture: false) == nil)
    }
  }
}

@Test func modelFailureRecordsFullReasonOnceAcrossPollsAndRedactsSignedURLs() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let local = LocalCapture(directory: root.appendingPathComponent("Captures/model"), upload: nil)
  let trace = String(repeating: "line\n", count: 200) + "last line"
  let job: [String: Any] = [
    "recipe": "model-reconstruct", "status": "error", "createdAt": "2026",
    "error": "https://example.invalid/?signature=private " + trace,
    "steps": [["stageId": "mesh", "status": "error", "ordinal": 2, "metrics": ["modelPhase": "texture"]]]
  ]
  let data = try JSONSerialization.data(withJSONObject: ["status": "error", "jobs": [job]])
  let remote = try JSONDecoder().decode(CatalogCaptureState.self, from: data)
  let progress = try #require(remote.modelProgress)
  #expect(progress.phase == .texture && !progress.ready)
  ModelDiagnostics.recordJob(progress, previous: nil, for: local)
  ModelDiagnostics.recordJob(progress, previous: progress, for: local)
  let lines = try Data(contentsOf: UploadDiagnostics.file(in: local.uploadDirectory)).split(separator: 10)
  #expect(lines.count == 1)
  let row = try #require(JSONSerialization.jsonObject(with: lines[0]) as? [String: Any])
  #expect(row["detail"] as? String == "[redacted] " + trace)
  #expect(!FileManager.default.fileExists(atPath: local.directory.path))
}

@Test func modelDetailUsesIconControlsAndRequiresConfirmationBeforeProcessing() throws {
  // SwiftUI is outside the Linux target. Check the wiring to the tested catalog and viewer policies.
  let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
  let home = try String(contentsOf: app.appendingPathComponent("HomeScreen.swift"), encoding: .utf8)
  let button = try #require(home.range(of: "if scanTools, capture.showRefine {"))
  #expect(CaptureStatus.cloudRefineEstimatedCost == "$1–3")
  let confirm = try #require(home.range(of: "ScanConfirmation(action: .refine)"))
  let action = home[button.upperBound..<confirm.lowerBound]
  #expect(action.contains("operation.active = .refine"))
  #expect(action.contains("Image(systemName: \"cube\")"))
  #expect(!action.contains("refineInCloud("))
  #expect(home[confirm.upperBound...].contains("refineInCloud(capture.local)"))
  let display = try #require(home.range(of: "private struct ModelSteps: View"))
  let end = try #require(home.range(of: "private struct ReconstructionStatus: View"))
  let steps = home[display.upperBound..<end.lowerBound]
  #expect(steps.contains("Phase.allCases") && !steps.contains(".red"))
  #expect(steps.contains("progress.failure != nil") && steps.contains("exclamationmark.circle.fill"))
  #expect(steps.components(separatedBy: "Text(").count == 2)
  #expect(steps.contains(#"Text("\(progress.percent)%")"#))
  #expect(!home.contains("viewerSource != nil { viewing = true }"))
  #expect(action.contains("CaptureStatus.cloudRefineEstimatedCost"))
  #expect(home.contains("ModelRing(id: capture.id"))
  let viewer = try String(contentsOf: app.appendingPathComponent("ScanViewer.swift"), encoding: .utf8)
  #expect(viewer.contains("if source.format == .model"))
  #expect(viewer.contains("GLTFSCNSceneSource(asset: asset.value).defaultScene"))
}

@Test func storedUploadLeavesThePostScanScreen() {
  #expect(PostScanExit.leaves(.stored, replaying: false))
  #expect(!PostScanExit.leaves(.stored, replaying: true))
  for phase in [UploadPresentation.Phase.uploading, .paused, .failed] {
    #expect(!PostScanExit.leaves(phase, replaying: false))
  }
}

@Test func placeRetryRequiresAnExistingSafeAction() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/test")
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  var upload = try UploadState(name: "Room", totalBytes: 100)
  upload.lastError = "Upload failed"
  let failed = UploadPresentation(upload, starting: false, waiting: false)
  let busy = UploadPresentation(upload, starting: true, waiting: false)
  var row = CaptureRow(LocalCapture(directory: directory, upload: upload))
  func retry(_ transfer: UploadPresentation, job: ModelJob.Phase? = nil, enabled: Bool = true,
    signedIn: Bool = true, issue: String? = nil) -> PlaceRetry? {
    PlaceRetry.scan(row, upload: transfer, issue: issue, signedIn: signedIn,
      model: job, canBuild: enabled)
  }
  #expect(retry(failed) == .upload)
  #expect(retry(failed, job: .failed) == .upload)
  #expect(retry(failed, job: .failed, signedIn: false) == .phone)
  #expect(retry(failed, job: .failed, issue: "Sign in") == .phone)
  #expect(retry(failed, job: .failed, issue: "Location needed") == .phone)
  #expect(retry(busy) == nil)
  #expect(retry(failed, signedIn: false) == nil)
  #expect(retry(failed, issue: "Location needed") == nil)
  #expect(retry(failed, issue: "Sign in") == nil)
  upload.storedInCloud = true
  let stored = UploadPresentation(upload, starting: false, waiting: false)
  row = CaptureRow(LocalCapture(directory: directory, upload: upload))
  row.remote = try JSONDecoder().decode(CatalogCaptureState.self, from: Data(#"{"status":"error","jobs":[]}"#.utf8))
  #expect(PlaceStatus.scan(row, job: nil, upload: stored).word == "Failed")
  #expect(retry(stored) == nil)
  #expect(retry(stored, issue: "Retry cloud") == nil)
  try CloudRefineIntent.confirm(for: row.local)
  #expect(retry(stored, issue: "Retry cloud") == .upload)
  try CloudRefineIntent.complete(for: row.local)
  #expect(retry(stored, job: .failed) == .phone)
  #expect(retry(stored, job: .failed, enabled: false) == nil)
  #expect(retry(stored, job: .running) == nil)
  try Data().write(to: directory.appendingPathComponent("frames.jsonl"))
  #expect(row.local.interrupted)
  #expect(retry(failed, job: .failed) == nil)
  try FileManager.default.removeItem(at: directory.appendingPathComponent("frames.jsonl"))
  try JSONEncoder().encode(StoredScan(captureID: UUID(), bytes: 100))
    .write(to: directory.appendingPathComponent(StoredScan.file))
  #expect(retry(failed, job: .failed) == nil)
}

@Test(arguments: [("splat", true), ("mesh", false)])
func aFinishedScanWithoutASplatNeverAsksForOne(kind: String, splat: Bool) throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/room")
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  var upload = try UploadState(name: "Room", totalBytes: 10)
  upload.captureID = UUID().uuidString
  let local = LocalCapture(directory: directory, upload: upload)
  // Earlier builds wrote this for every finished scan.
  try CloudSplatRecord(siteID: UUID(), scanID: UUID()).save(for: local)
  let json = """
    {"status":"complete","jobs":[{"recipe":"photo-mesh","status":"complete","createdAt":"2026",
      "steps":[{"stageId":"mesh","status":"complete","ordinal":2,"metrics":{},
      "artifacts":[{"kind":"\(kind)","storageKey":"runs/job/mesh/real/lod0.glb"}]}]}]}
    """
  let remote = try JSONDecoder().decode(CatalogCaptureState.self, from: Data(json.utf8))
  let source = ViewerSource(capture: local, api: URL(string: "https://example.invalid/api/v1"),
    remote: remote, fixture: false)
  #expect((source != nil) == splat)
}
