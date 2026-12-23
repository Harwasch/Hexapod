import Foundation
import Upload

#if os(iOS)
  import BackgroundTasks
#endif

/// The background session carries every signed part with the app closed. When a URL lapses
/// or a window fails while nothing is running, only the app can sign again: iOS runs this
/// task some time after the app leaves the screen. A swipe-away cancels both the transfers
/// and this task; the next launch resumes from the scene's first activation.
enum UploadRefresh {
  /// Must match BGTaskSchedulerPermittedIdentifiers in project.yml.
  static let identifier = "hex.upload.refresh"
  /// Give the running parts time to finish on their own first.
  static let delay: TimeInterval = 15 * 60

  /// Paused uploads count; a permanent failure waits for the person's retry.
  static func needed(_ states: some Sequence<UploadState>) -> Bool {
    states.contains { !$0.uploadComplete && $0.lastError == nil }
  }
}

#if os(iOS)
  extension UploadRefresh {
    /// Call before launch finishes. iOS raises if this identifier is missing from Info.plist.
    static func register() {
      _ = BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: nil) { task in
        Self.run(task)
      }
    }

    static func schedule() {
      let request = BGProcessingTaskRequest(identifier: identifier)
      request.requiresNetworkConnectivity = true
      request.earliestBeginDate = Date(timeIntervalSinceNow: delay)
      try? BGTaskScheduler.shared.submit(request)
    }

    private static func run(_ task: BGTask) {
      let finish = RefreshCompletion(task)
      let work = Task { @MainActor in
        await CaptureUploadQueue.shared.resumeQueued(models: .shared)
        if CaptureUploadQueue.shared.hasUnfinishedUploads { Self.schedule() }
        finish.complete(success: true)
      }
      task.expirationHandler = {
        work.cancel()
        finish.complete(success: false)
      }
    }
  }

  /// BGTask completes once, from whichever of the work or the expiration ends first.
  private final class RefreshCompletion: @unchecked Sendable {
    private let lock = NSLock()
    private var task: BGTask?
    init(_ task: BGTask) { self.task = task }
    func complete(success: Bool) {
      lock.lock()
      let task = self.task
      self.task = nil
      lock.unlock()
      task?.setTaskCompleted(success: success)
    }
  }
#endif
