import Capture
import Foundation
import Upload

#if os(iOS)
  import Observation
  import UIKit

  @MainActor private final class UploadBackgroundTask {
    private var identifier = UIBackgroundTaskIdentifier.invalid

    init() {
      identifier = UIApplication.shared.beginBackgroundTask(withName: "Capture upload") { [weak self] in
        self?.end()
      }
    }

    func end() {
      guard identifier != .invalid else { return }
      UIApplication.shared.endBackgroundTask(identifier)
      identifier = .invalid
    }
  }
#endif

/// Retained independently of the camera screen. Archives, upload state and part PUTs
/// survive Done; relaunch reconnects URLSession using the same durable upload folder.
#if os(iOS)
  @Observable
#endif
@MainActor final class CaptureUploadQueue {
  static let shared = CaptureUploadQueue()
  private let fixtureAPI: (any FixtureCaptureServing)?
  init(fixtureAPI: (any FixtureCaptureServing)? = LaunchMode.current.captureAPI) {
    self.fixtureAPI = fixtureAPI
  }
  private var uploaders: [String: BundleUploader] = [:]
  private var refinementTasks: [String: Task<Void, Never>] = [:]
  private(set) var pendingRefinements: Set<String> = []
  private var starting: Set<String> = []
  private(set) var states: [String: UploadState] = [:]
  private(set) var issues: [String: String] = [:]
  private(set) var uploadRevision = 0

  // Each window can start from a delegate callback long after enqueue returned.
  private static func beginBackgroundTask() -> BundleUploader.FinishBackgroundTask {
    #if os(iOS)
      let task = UploadBackgroundTask()
      return { task.end() }
    #else
      return {}
    #endif
  }

  func enqueue(_ capture: LocalCapture, siteName: String? = nil, siteID: UUID? = nil) async {
    await start(capture, siteName: siteName, siteID: siteID)
    uploadRevision += 1
  }

  private func start(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async {
    let id = capture.id
    guard !starting.contains(id) else { return }
    if let fixtureAPI {
      do {
        states[id] = try await fixtureAPI.store(capture, siteName: siteName, siteID: siteID)
        issues[id] = nil
      } catch { issues[id] = "Retry upload" }
      return
    }
    let config = ServiceConfiguration(defaults: .standard)
    guard !config.writeToken.isEmpty || capture.upload != nil || uploaders[id] != nil else {
      issues[id] = "Sign in"
      return
    }
    guard let api = config.apiRoot else {
      issues[id] = "API unavailable"
      return
    }
    starting.insert(id)
    defer { starting.remove(id) }
    do {
      let details = await Task.detached { capture.details }.value
      let chosenName = siteName ?? details?.siteName
      let chosenSiteID = siteID ?? details?.siteID
      let uploader: BundleUploader
      if let existing = uploaders[id] {
        uploader = existing
      } else {
        let prepared = try await Task.detached(priority: .utility) {
          let directory = capture.uploadDirectory
          let archive = directory.appendingPathComponent("capture.hexcap")
          try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
          if !FileManager.default.fileExists(
            atPath: directory.appendingPathComponent("upload.json").path)
          {
            // Remove only an uncommitted archive left by an interrupted archive write.
            if FileManager.default.fileExists(atPath: archive.path) {
              try FileManager.default.removeItem(at: archive)
            }
            try CaptureArchive.write(bundle: capture.directory, to: archive)
          }
          return try BundleUploader(
            directory: directory, archive: archive,
            name: chosenName ?? "Capture", siteID: chosenSiteID, apiBase: api,
            token: { APICredentials.token }, beginBackgroundTask: Self.beginBackgroundTask)
        }.value
        // A background wake may have reattached while the archive was being prepared.
        uploader = uploaders[id] ?? prepared
        uploaders[id] = uploader
      }
      issues[id] = nil
      do {
        try await uploader.resume()
      } catch UploadError.missingCredentials {
        issues[id] = "Sign in"
      } catch {
        issues[id] = "Retry upload"
      }
      states[id] = await uploader.snapshot
    } catch UploadError.missingLocation { issues[id] = "Location needed" } catch {
      issues[id] = "Retry upload"
    }
  }

  func refresh(_ capture: LocalCapture) async {
    if let uploader = uploaders[capture.id] {
      states[capture.id] = await uploader.snapshot
    } else {
      states[capture.id] = try? UploadState.load(
        from: capture.uploadDirectory.appendingPathComponent("upload.json"))
    }
    if let state = states[capture.id] {
      if state.lastError != nil || state.paused == true {
        if issues[capture.id] == nil { issues[capture.id] = "Retry upload" }
      } else if issues[capture.id] == "Retry upload" {
        issues[capture.id] = nil
      }
    }
  }

  func resumeQueued() async {
    let root = LaunchMode.current.captureRoot
    let captures = (try? await Task.detached { try LocalCapture.list(at: root) }.value) ?? []
    for capture in captures {
      await start(capture, siteName: nil, siteID: nil)
      if CloudRefineIntent.pending(for: capture) { monitorRefinement(capture) }
    }
    uploadRevision += 1
  }

  /// Called only after the product's cost confirmation. Upload completion may be
  /// delivered by URLSession after this screen closes; the intent survives relaunch.
  func requestRefinement(_ capture: LocalCapture) async throws {
    if fixtureAPI == nil, APICredentials.token.isEmpty { throw APICredentials.CredentialError.unavailable }
    try CloudRefineIntent.confirm(for: capture)
    issues[capture.id] = nil
    await enqueue(capture)
    if fixtureAPI != nil {
      try await refineInCloud(capture)
      try CloudRefineIntent.complete(for: capture)
    } else { monitorRefinement(capture) }
  }
  private func monitorRefinement(_ capture: LocalCapture) {
    guard refinementTasks[capture.id] == nil else { return }
    pendingRefinements.insert(capture.id)
    refinementTasks[capture.id] = Task { [self] in
      defer {
        refinementTasks[capture.id] = nil
        pendingRefinements.remove(capture.id)
      }
      while !Task.isCancelled && CloudRefineIntent.pending(for: capture) {
        await refresh(capture)
        if states[capture.id]?.uploadComplete == true {
          do {
            try await refineInCloud(capture)
            try CloudRefineIntent.complete(for: capture)
            issues[capture.id] = nil
          } catch { issues[capture.id] = "Retry cloud" }
          return
        }
        if issues[capture.id] != nil { return }
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
      }
    }
  }

  func refineInCloud(_ capture: LocalCapture) async throws {
    if let fixtureAPI {
      states[capture.id] = try await fixtureAPI.refine(capture)
      return
    }
    let config = ServiceConfiguration(defaults: .standard)
    guard let base = config.apiRoot else { throw UploadError.invalidURL }
    let uploader: BundleUploader
    if let existing = uploaders[capture.id] {
      uploader = existing
    } else {
      uploader = try BundleUploader(
        directory: capture.uploadDirectory, apiBase: base,
        token: { APICredentials.token }, beginBackgroundTask: Self.beginBackgroundTask)
      uploaders[capture.id] = uploader
    }
    try await uploader.refineInCloud()
    states[capture.id] = await uploader.snapshot
  }

  func reconnect(identifier: String, completion: @escaping @MainActor @Sendable () -> Void) async {
    if LaunchMode.current.isUITest {
      completion()
      return
    }
    let root = LaunchMode.current.captureRoot
    let captures = (try? await Task.detached { try LocalCapture.list(at: root) }.value) ?? []
    for capture in captures {
      guard let state = capture.upload,
        identifier == "hex.bundle." + state.bundleID.uuidString.lowercased(),
        let base = state.apiBase.flatMap(URL.init(string:))
      else { continue }
      do {
        let uploader: BundleUploader
        if let existing = uploaders[capture.id] {
          uploader = existing
        } else {
          uploader = try BundleUploader(
            directory: capture.uploadDirectory, apiBase: base,
            token: { APICredentials.token }, beginBackgroundTask: Self.beginBackgroundTask)
          uploaders[capture.id] = uploader
        }
        await uploader.onBackgroundEventsFinished { [weak self] in
          self?.uploadRevision += 1
          completion()
        }
        return
      } catch { break }
    }
    completion()
  }

  static func progress(_ state: UploadState?) -> Double {
    state?.progress ?? 0
  }
}
