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
  #expect(home.components(separatedBy: "UploadIndicator(upload:").count == 3)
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
  let capture = LocalCapture(directory: URL(fileURLWithPath: "/fixture"), upload: upload)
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
