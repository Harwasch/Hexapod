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
    /// Register once before launch finishes. A missing Info.plist entry returns false.
    static func register() {
      _ = BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: .main) { task in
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
        await PhoneAccount.shared.refresh()
        await CaptureUploadQueue.shared.resumeQueued(models: .shared)
        guard !Task.isCancelled else { return }
        finish.complete(success: true, reschedule: CaptureUploadQueue.shared.hasUnfinishedUploads)
      }
      task.expirationHandler = {
        work.cancel()
        finish.complete(success: false, reschedule: true)
      }
    }
  }

  /// BGTask completes once, from whichever of the work or the expiration ends first.
  private final class RefreshCompletion: @unchecked Sendable {
    private let lock = NSLock()
    private var task: BGTask?
    init(_ task: BGTask) { self.task = task }
    func complete(success: Bool, reschedule: Bool) {
      lock.lock()
      let task = self.task
      self.task = nil
      lock.unlock()
      guard let task else { return }
      if reschedule { UploadRefresh.schedule() }
      task.setTaskCompleted(success: success)
    }
  }
#endif
