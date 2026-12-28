import Foundation

struct StoredScanTrigger: Hashable {
  let active, recording: Bool
  let uploads: Int
}

extension StoredScanSweep {
  /// The app's own pass: real queues, the signed-in server, and a saved thumbnail.
  func freeUploaded() async {
    let configuration = ServiceConfiguration(defaults: .standard)
    guard let api = configuration.apiRoot else { return }
    let freed = await run(root: LaunchMode.current.captureRoot, api: api, idle: { capture in
      let models = ModelQueue.shared
      let phase = models.jobs[capture.id]?.phase
      let building = phase == .queued || phase == .running || phase == .paused
      return !RoomActivity.shared.recording && models.active != capture.id && !building
        && CaptureUploadQueue.shared.finished(capture)
    }, poster: { capture in
      _ = await CapturePreview.image(directory: capture.directory)
    }, confirm: { try await SceneHTTP.stored($0, configuration: configuration) })
    // An upload can be waiting for exactly this space.
    if freed > 0 { await CaptureUploadQueue.shared.resumeQueued(models: .shared) }
  }
}
