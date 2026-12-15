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
  #expect(CaptureStatus.symbol(label: "Stored in cloud") == "checkmark.icloud")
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
