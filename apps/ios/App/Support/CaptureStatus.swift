import Foundation
import Globe
import Upload

/// Upload bytes describe transfer only; reconstruction always comes from the server.
enum CaptureStatus {
  /// Route UI-test catalog reads through the same in-process API as upload/refine.
  static func fetch(_ capture: LocalCapture, configuration: ServiceConfiguration,
    fixture: (any FixtureCaptureServing)? = LaunchMode.current.captureAPI
  ) async throws -> CatalogCaptureState? {
    if let fixture { return try await fixture.status(capture) }
    guard let base = configuration.apiRoot, capture.upload?.uploadComplete == true,
      let id = capture.upload?.captureID.flatMap(UUID.init(uuidString:)) else { return nil }
    return try await CatalogCaptureState.fetch(captureID: id, baseURL: base,
      transport: PhoneReads.Transport(configuration: configuration))
  }

  /// Display estimate per scan, not a quote; keep confirmation copy sourced here.
  static let cloudRefineEstimatedCost = "$1–3"

  private static func jobRunning(_ remote: CatalogCaptureState?) -> Bool {
    // Globe's catalog label already follows the latest job and active training step.
    remote?.jobs?.isEmpty == false
      && (remote?.label == "Processing" || remote?.label.hasPrefix("Training") == true)
  }
  static func refineVisible(upload: UploadState?, remote: CatalogCaptureState?) -> Bool {
    upload?.uploadComplete == true && upload?.captureID != nil && remote?.status != "complete"
  }
  static func refineEnabled(
    upload: UploadState?, remote: CatalogCaptureState?, unavailable: Bool
  ) -> Bool {
    refineVisible(upload: upload, remote: remote) && !unavailable && remote != nil
      && !jobRunning(remote)
      && (remote?.label.hasPrefix("Failed") == true
        || (remote?.status == "not-started" && upload?.jobID == nil))
  }
  static func trainedRoute(upload: UploadState?, remote: CatalogCaptureState?) -> GlobeRoute? {
    guard remote?.status == "complete", let siteID = remote?.siteId,
      let scanID = upload?.captureID.flatMap(UUID.init(uuidString:))
    else { return nil }
    return GlobeRoute(siteID: siteID, scanID: scanID)
  }
  static func label(upload: UploadState?, remote: CatalogCaptureState?, unavailable: Bool) -> String
  {
    guard let upload else { return "Connecting…" }
    if upload.uploadComplete {
      if unavailable { return "Connection unavailable" }
      if upload.jobID == nil, remote?.status == "not-started", remote?.jobs?.isEmpty == true {
        return "Stored in cloud"
      }
      return remote?.label ?? "Connecting…"
    }
    return upload.transferLabel
  }
}

/// Keep transfer status independent of catalog availability and reconstruction.
struct UploadPresentation {
  enum Phase { case uploading, paused, failed, stored }
  let phase: Phase
  let progress: Double
  let percent: String
  let speedAndTime: String
  let pause: UploadPause?
  var canRetry: Bool { phase == .paused || phase == .failed }

  init(_ upload: UploadState?, starting: Bool, waiting: Bool, failed: Bool = false) {
    progress = CaptureUploadQueue.progress(upload)
    percent = upload?.progressLabel ?? "0%"
    speedAndTime = BuildStatus.speedAndTime(rate: upload?.bytesPerSecond,
      remaining: (upload?.totalBytes ?? 0) - (upload?.confirmedBytes ?? 0))
    pause = upload?.pauseReason
    if upload?.uploadComplete == true { phase = .stored }
    else if !starting && (failed || upload?.lastError != nil) { phase = .failed }
    else if waiting || (!starting && (upload == nil || upload?.paused == true)) { phase = .paused }
    else { phase = .uploading }
  }
}

/// The post-scan screen is not a destination. Once the archive is stored it shows the
/// cloud check for a beat, then returns to the scan's place on its own.
enum PostScanExit {
  static let beat: Duration = .milliseconds(1200)
  static func leaves(_ phase: UploadPresentation.Phase, replaying: Bool) -> Bool {
    phase == .stored && !replaying
  }
}
