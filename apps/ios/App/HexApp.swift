import Combine
import Globe
import SwiftUI
import UIKit

@main
struct HexApp: App {
  @UIApplicationDelegateAdaptor(UploadLifecycle.self) private var uploadLifecycle
  @Environment(\.scenePhase) private var scenePhase
  init() {
    if LaunchMode.current.isUITest {
      ExpertTab.resetForTesting(LaunchMode.current)
      // Keep UIKit presentations working; quiet SwiftUI transitions below.
      do { try LaunchMode.current.prepareCaptureStorage() } catch {
        assertionFailure("Could not reset UI-test capture storage")
      }
    } else {
      Task.detached(priority: .background) {
        ScanPreviewGeometry.removeOrphans(captures: LaunchMode.current.captureRoot, cache: .cachesDirectory)
      }
    }
  }

  var body: some Scene {
    WindowGroup {
      Group {
        if PhoneAccount.shared.pending?.blocked == true {
          AccountScreen(account: .shared)
        } else if PhoneAccount.shared.guestOffer != nil {
          GuestRecordings(account: .shared)
        } else {
          HomeScreen()
        }
      }
        .id(PhoneAccount.shared.scope)
        .preferredColorScheme(.dark)
        .transaction { transaction in
          if LaunchMode.current.isUITest {
            transaction.animation = nil
            transaction.disablesAnimations = true
          }
        }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didReceiveMemoryWarningNotification)
          .receive(on: DispatchQueue.main)) { _ in
          ModelQueue.shared.pauseAll()
        }
        .onReceive(NotificationCenter.default.publisher(for: ProcessInfo.thermalStateDidChangeNotification)
          .receive(on: DispatchQueue.main)) { _ in
          ModelQueue.shared.environment(hot: PhoneModel.tooHot)
        }
        .onChange(of: LivePriority.held(background: scenePhase == .background,
          recording: RoomActivity.shared.recording,
          stream: ScanPreferences.enabled(ScanPreferences.stream)), initial: true) { _, live in
          CaptureUploadQueue.shared.setLivePriority(live)
        }
        .task(id: scenePhase == .active && !RoomActivity.shared.recording) {
          guard scenePhase == .active, !RoomActivity.shared.recording, !LaunchMode.current.isUITest else { return }
          await PhoneAccount.shared.discoverServices()
          if GuestConsent.shared.accepted { await CaptureUploadQueue.shared.resumeQueued(models: .shared) }
        }
        .task(id: scenePhase == .active && !RoomActivity.shared.recording) {
          guard scenePhase == .active, !RoomActivity.shared.recording, !LaunchMode.current.isUITest else { return }
          PhoneAccount.shared.showGuestRecordings(automatic: true)
          await PhoneAccount.shared.refresh()
          try? await PhoneAccount.shared.reload()
        }
        // A sign-in's token lasts 15 minutes; a long scan or upload outlives several.
        .task(id: scenePhase) {
          guard scenePhase != .background, !LaunchMode.current.isUITest else { return }
          while !Task.isCancelled {
            await PhoneAccount.shared.refresh()
            try? await Task.sleep(for: .seconds(60))
          }
        }
        .task(id: PhoneAccount.shared.scope) {
          guard !LaunchMode.current.isUITest, PhoneAccount.shared.pending?.blocked != true else { return }
          await CaptureUploadQueue.shared.resumeQueued(models: .shared)
        }
        // Uploaded scans leave the phone: after each finished pass, and when a scan ends.
        .onChange(of: StoredScanTrigger(active: scenePhase == .active, recording: RoomActivity.shared.recording,
          uploads: CaptureUploadQueue.shared.uploadRevision), initial: true) { _, now in
          guard now.active, !now.recording, !LaunchMode.current.isUITest else { return }
          Task { await StoredScanSweep.shared.freeUploaded() }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
          ModelQueue.shared.environment(foreground: phase == .active,
            hot: PhoneModel.tooHot)
          if phase == .background, !LaunchMode.current.isUITest,
            CaptureUploadQueue.shared.hasUnfinishedUploads {
            UploadRefresh.schedule()
          }
          guard phase == .active else { return }
          Task {
            await PhoneAccount.shared.refresh()
            await CaptureUploadQueue.shared.resumeQueued(models: .shared)
          }
          // Start the idle-stopped room and scene services before anyone presses Scan.
          if !LaunchMode.current.isUITest {
            Task { await LiveWake.shared.foreground(configuration: ServiceConfiguration(defaults: .standard)) }
          }
        }
    }
  }
}

@MainActor final class UploadLifecycle: NSObject, UIApplicationDelegate {
  func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
  ) -> Bool {
    UploadRefresh.register()
    return true
  }

  func application(
    _ application: UIApplication,
    handleEventsForBackgroundURLSession identifier: String,
    completionHandler: @escaping () -> Void
  ) {
    let completion = UploadCompletion(completionHandler)
    Task {
      await PhoneAccount.shared.refresh()
      await CaptureUploadQueue.shared.reconnect(identifier: identifier) { completion.finish() }
    }
  }
}

@MainActor private final class UploadCompletion {
  private let handler: () -> Void
  init(_ handler: @escaping () -> Void) { self.handler = handler }
  func finish() { handler() }
}
