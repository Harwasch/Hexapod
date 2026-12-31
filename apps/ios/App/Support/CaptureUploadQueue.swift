import Capture
import Foundation
import Networking
import Upload

#if os(iOS)
  import Network
  import Observation
  import UIKit

  @MainActor final class CaptureBackgroundTask {
    private var identifier = UIBackgroundTaskIdentifier.invalid

    init(_ name: String) {
      identifier = UIApplication.shared.beginBackgroundTask(withName: name) { [weak self] in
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
  static let shared = CaptureUploadQueue(scoped: true)
  private let scoped: Bool
  var activeRoot: () -> URL = { LaunchMode.current.captureRoot }
  func passRoot(_ requested: URL) -> URL { scoped ? activeRoot() : requested }
  func owns(_ capture: LocalCapture) -> Bool {
    !moving && (!scoped || capture.belongs(to: activeRoot()))
  }

  private func boundToken(_ capture: LocalCapture) -> @Sendable () -> String {
    if !scoped { return credential }
    let scope = AccountKeeper.shared.scope
    return {
      guard capture.belongs(to: LaunchMode.current.captureRoot) else { return "" }
      return AccountKeeper.shared.token(for: scope)
    }
  }

  private func boundTransport(_ capture: LocalCapture) -> AccountUploadTransport {
    AccountUploadTransport(inner: uploadTransport, directory: capture.uploadDirectory,
      binding: scoped ? AccountKeeper.shared.scope : nil)
  }

  private let wake = UploadWake()

  private func schedule(_ book: UploadRetryBook) {
    guard scoped, book.serverDelay == true, let deadline = book.nextAttempt else { return }
    #if os(iOS)
      wake.schedule(deadline) { [weak self] in await self?.resumeQueued(models: .shared) }
    #endif
  }

  private var moving = false
  func prepareMove() async {
    moving = true
    let active = Array(uploaders.values)
    let preparing = Array(starts.values)
    leaveAccount()
    for upload in active { await upload.abandon() }
    for task in preparing { await task.value }
  }

  func finishMove() {
    moving = false
    #if os(iOS)
      Task { await resumeQueued(models: .shared) }
    #endif
  }

  func leaveAccount() {
    wake.cancel()
    for task in refinementTasks.values { task.cancel() }
    for task in starts.values { task.cancel() }
    for uploader in uploaders.values { Task { await uploader.abandon() } }
    uploaders.removeAll()
    states.removeAll()
    issues.removeAll()
    uploadRevision += 1
  }

  #if os(iOS)
    private let network = NWPathMonitor()
  #endif
  private(set) var offline = false
  private var resuming = false
  private var resumeAgain: URL?
  private var livePriority = false

  func setLivePriority(_ active: Bool) {
    livePriority = active
    for uploader in uploaders.values {
      Task { await uploader.setLivePriority(livePriority) }
    }
  }

  private var preparationFailures: Set<String> = []
  private let fixtureAPI: (any FixtureCaptureServing)?
  init(fixtureAPI: (any FixtureCaptureServing)? = LaunchMode.current.captureAPI, scoped: Bool = false) {
    self.scoped = scoped
    self.fixtureAPI = fixtureAPI
    #if os(iOS)
      if fixtureAPI == nil {
        network.pathUpdateHandler = { [weak self] path in
          let offline = path.status != .satisfied
          Task { @MainActor [weak self] in
            guard let self else { return }
            let restored = self.offline && !offline
            self.offline = offline
            if restored { await self.resumeQueued(models: .shared) }
          }
        }
        network.start(queue: .main)
      }
    #endif
  }
  private var uploaders: [String: BundleUploader] = [:]
  private var refinementTasks: [String: Task<Void, Never>] = [:]
  private(set) var pendingRefinements: Set<String> = []
  // LocalCapture is an immutable UI snapshot. Ignore its pre-reset completion.
  private var replaced: Set<String> = []
  private var starts: [String: Task<Void, Never>] = [:]
  private var processing: [String: Task<Void, Error>] = [:]
  private func busy(_ id: String) -> Bool { starts[id] != nil || processing[id] != nil }
  private(set) var states: [String: UploadState] = [:]
  private(set) var issues: [String: String] = [:]
  private(set) var uploadRevision = 0
  static let parallelStarts = 4
  nonisolated static func recorded(_ capture: LocalCapture) -> Date {
    let values = try? capture.directory.resourceValues(forKeys: [.creationDateKey, .contentModificationDateKey])
    return values?.creationDate ?? values?.contentModificationDate ?? .distantPast
  }

  // A disk reload or a background wake can beat the observation task to
  // MainActor. Never cover a newer acknowledgement with an older snapshot.
  private func current(_ live: UploadState?, disk: UploadState?) -> UploadState? {
    guard let live else { return disk }
    guard let disk, disk.bundleID == live.bundleID else { return live }
    if (disk.uploadComplete && !live.uploadComplete) || disk.progress > live.progress {
      return disk
    }
    return live
  }

  private func saved(_ capture: LocalCapture) -> UploadState? {
    replaced.contains(capture.id) ? nil : capture.upload
  }

  func presentation(for capture: LocalCapture, backgrounded: Bool) -> UploadPresentation {
    let id = capture.id
    let waiting = backgrounded || offline || (!busy(id) &&
      (issues[id] != nil || uploaders[id] == nil))
    return UploadPresentation(current(states[id], disk: saved(capture)), starting: busy(id),
      waiting: waiting, failed: preparationFailures.contains(id))
  }

  func canDelete(_ capture: LocalCapture) -> Bool {
    guard owns(capture), !capture.quarantined, !busy(capture.id) else { return false }
    if capture.interrupted { return !RecordingDirectories.shared.contains(capture.directory) }
    guard let state = states[capture.id] ?? saved(capture) else { return issues[capture.id] != nil }
    return state.uploadComplete || state.lastError != nil || state.paused == true
  }

  /// Nothing here is sending, preparing or refining the scan.
  func finished(_ capture: LocalCapture) -> Bool {
    !busy(capture.id) && refinementTasks[capture.id] == nil
      && !replaced.contains(capture.id) && states[capture.id]?.uploadComplete != false
  }

  func attach(_ uploader: BundleUploader, to capture: LocalCapture) {
    guard uploaders[capture.id] == nil else { return }
    uploaders[capture.id] = uploader
    let updates = uploader.updates
    Task { [weak self, weak uploader] in
      for await _ in updates {
        guard let self, let uploader, self.uploaders[capture.id] === uploader else { return }
        await self.refresh(capture)
        // A delegate's advance() has no enqueue caller to catch the 409.
        // Give a foreground start first refusal and never reset its successor.
        if self.states[capture.id]?.archiveIncomplete == true {
          await self.starts[capture.id]?.value
          guard self.uploaders[capture.id] === uploader,
            !FileManager.default.fileExists(atPath: capture.uploadDirectory
              .appendingPathComponent(FullArchive.marker).path) else { return }
          await self.enqueue(capture)
          return
        }
      }
    }
  }

  // Each window can start from a delegate callback long after enqueue returned.
  private static func beginBackgroundTask() -> BundleUploader.FinishBackgroundTask {
    #if os(iOS)
      let task = CaptureBackgroundTask("Capture upload")
      return { task.end() }
    #else
      return {}
    #endif
  }

  /// `manual` is a person tapping retry: it clears back-off and a give-up.
  func enqueue(_ capture: LocalCapture, siteName: String? = nil, siteID: UUID? = nil,
    manual: Bool = false) async {
    await start(capture, siteName: siteName, siteID: siteID, manual: manual)
    if (manual || replaced.contains(capture.id)) && CloudRefineIntent.pending(for: capture) {
      monitorRefinement(capture)
    }
    uploadRevision += 1
  }

  var now: @MainActor () -> Date = { Date() }

  /// Automatic attempts obey the upload's retry book; a dead one stops and shows Failed.
  private func admit(_ capture: LocalCapture, manual: Bool) async -> Bool {
    let id = capture.id
    let directory = capture.uploadDirectory
    var book = UploadRetryBook.current(directory, now: now())
    let state = states[id] ?? saved(capture)
    if state?.uploadComplete == true || state?.archiveIncomplete == true {
      UploadRetryBook.clear(directory)
      return true
    }
    switch book.decide(now: now(), manual: manual) {
    case .run:
      if manual {
        // A rejected upload starts again from the kept archive.
        if book.gaveUp == "rejected" { await setAside(capture) }
        book.restart(now: now())
        book.save(directory)
        preparationFailures.remove(id)
      }
      return true
    case .wait:
      schedule(book)
      if book.unavailable == true { issues[id] = "Temporarily unavailable" }
      // A cold processing wake during back-off must still schedule the next attempt.
      if states[id] == nil { states[id] = state }
      if issues[id] == nil { issues[id] = "Retry upload" }
      return false
    case .failed(let reason):
      if book.gaveUp == nil {
        book.gaveUp = reason
        book.save(directory)
      }
      await stop(capture)
      preparationFailures.insert(id)
      issues[id] = "Retry upload"
      return false
    }
  }

  private func record(_ error: any Error, for capture: LocalCapture) async {
    var book = UploadRetryBook.current(capture.uploadDirectory, now: now())
    if let outage = error as? UploadOutage {
      if outage.database { issues[capture.id] = "Temporarily unavailable" }
      if book.serverDelay == true { schedule(book); return }
    }
    book.failed(error, now: now())
    book.save(capture.uploadDirectory)
    schedule(book)
    if book.gaveUp != nil {
      await stop(capture)
      preparationFailures.insert(capture.id)
    }
  }

  private func stop(_ capture: LocalCapture) async {
    guard let uploader = uploaders.removeValue(forKey: capture.id) else { return }
    await uploader.abandon()
  }

  private func setAside(_ capture: LocalCapture) async {
    await stop(capture)
    let state = capture.uploadDirectory.appendingPathComponent("upload.json")
    let kept = capture.uploadDirectory.appendingPathComponent(
      "upload.rejected-\(Int(now().timeIntervalSince1970)).json")
    try? FileManager.default.moveItem(at: state, to: kept)
    states[capture.id] = nil
  }

  private func start(_ capture: LocalCapture, siteName: String?, siteID: UUID?, manual: Bool = false) async {
    let id = capture.id
    // A freed scan is stored, and its files are no longer here to send.
    guard owns(capture), !capture.interrupted, !capture.freed, !busy(id) else { return }
    let task = Task { [self] in
      defer { starts[id] = nil }
      guard await admit(capture, manual: manual) else { return }
      await upload(capture, siteName: siteName, siteID: siteID)
    }
    starts[id] = task
    await task.value
  }

  private func upload(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async {
    let id = capture.id
    SessionJournal.note(.upload("queued"), in: capture.directory)
    defer {
      let status = states[id]?.uploadComplete == true ? "stored" : issues[id] ?? "started"
      SessionJournal.note(.upload(status), in: capture.directory)
    }
    guard await attempt(capture, siteName: siteName, siteID: siteID) else { return }
    guard await requireFullArchive(capture) else { return }
    // The server refuses only the short archive's size, so this rebuild goes through.
    if await attempt(capture, siteName: siteName, siteID: siteID) { issues[id] = "Retry upload" }
  }

  /// The server lost members the archive left out. Only this phone still has them:
  /// forget the upload state and the short archive, and never omit again for this scan.
  @discardableResult func requireFullArchive(_ capture: LocalCapture) async -> Bool {
    guard replaced.insert(capture.id).inserted else {
      issues[capture.id] = "Retry upload"
      return false
    }
    await stop(capture)
    do {
      try await Task.detached(priority: .utility) {
        try CaptureInventory.requireFullArchive(for: capture)
      }.value
    } catch {
      replaced.remove(capture.id)
      issues[capture.id] = "Retry upload"
      return false
    }
    states[capture.id] = nil
    issues[capture.id] = nil
    preparationFailures.remove(capture.id)
    return true
  }

  /// One pass of preparation and upload. True when the server asked for a full archive.
  private func attempt(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async -> Bool {
    let id = capture.id
    if states[id] == nil, FileManager.default.fileExists(
      atPath: capture.uploadDirectory.appendingPathComponent("upload.json").path) { states[id] = saved(capture) }
    issues[id] = nil
    preparationFailures.remove(id)
    if let fixtureAPI {
      do {
        states[id] = try await fixtureAPI.store(capture, siteName: siteName, siteID: siteID)
        issues[id] = nil
        if states[id]?.uploadComplete == true { UploadRetryBook.clear(capture.uploadDirectory) }
      } catch {
        issues[id] = "Retry upload"
        await record(error, for: capture)
      }
      return false
    }
    guard owns(capture) else { return false }
    let token = boundToken(capture)
    let transport = boundTransport(capture)
    guard !token().isEmpty || saved(capture) != nil || uploaders[id] != nil else {
      issues[id] = "Sign in"
      return false
    }
    guard let api = apiRoot() else {
      issues[id] = "API unavailable"
      return false
    }
    do {
      let details = await Task.detached { capture.details }.value
      let chosenName = siteName ?? details?.siteName
      let chosenSiteID = siteID ?? details?.siteID
      let uploader: BundleUploader
      if let existing = uploaders[id] {
        uploader = existing
      } else {
        // Live first: leave out what the server already holds from this scan's stream.
        var plan = UploadDiff.Plan()
        if let scan = UUID(uuidString: capture.id), FullArchive.mayOmit(in: capture.uploadDirectory) {
          plan = await UploadDiff.plan(bundle: capture.directory,
            api: api, bundleID: scan, token: token(), transport: transport)
        }
        let prepared = try await Task.detached(priority: .utility) { [plan] in
          let directory = capture.uploadDirectory
          let archive = directory.appendingPathComponent("capture.hexcap")
          try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
          // Reuse a legacy archive left between preparation and the first state save.
          let legacy = FileManager.default.fileExists(atPath: archive.path)
          if legacy && !FileManager.default.fileExists(atPath: directory.appendingPathComponent("upload.json").path) {
            try PreparedArchive.ensure(bundle: capture.directory, archive: archive, omitting: plan.omitting, movieSHA256: plan.movieSHA256)
          }
          // A site picked manually after Stop may exist only in the rejected state.
          let prior = try? UploadState.load(from: directory.appendingPathComponent(FullArchive.marker))
          if let original = prior?.apiBase, original != api.absoluteString { throw UploadError.invalidState }
          return try BundleUploader(
            directory: directory, archive: archive, bundle: legacy ? nil : capture.directory, omitting: plan.omitting,
            movieSHA256: plan.movieSHA256, name: chosenName ?? prior?.name ?? "Capture", scanID: prior?.bundleID ?? UUID(uuidString: id),
            placement: prior?.placement.map(BundlePlacementSource.explicit) ?? .bundleGPS,
            siteID: siteID ?? prior?.siteID ?? chosenSiteID, apiBase: api,
            token: token, transport: transport,
            beginBackgroundTask: Self.beginBackgroundTask,
            throughput: { SessionJournal.note(.upload($0), in: capture.directory) })
        }.value
        // A background wake may have reattached while the archive was being prepared.
        guard owns(capture) else { return false }
        uploader = uploaders[id] ?? prepared
        attach(uploader, to: capture)
      }
      issues[id] = nil
      do {
        if livePriority { await uploader.setLivePriority(true) }
        try await uploader.resume()
      } catch UploadError.archiveIncomplete {
        return true
      } catch UploadError.missingCredentials {
        issues[id] = "Sign in"
      } catch UploadError.http(401, _) {
        // No back-off: the next pass after a sign-in must run at once.
        issues[id] = "Sign in"
      } catch {
        issues[id] = "Retry upload"
        await record(error, for: capture)
      }
      states[id] = await uploader.snapshot
      if states[id]?.uploadComplete == true { UploadRetryBook.clear(capture.uploadDirectory) }
    } catch {
      UploadDiagnostics.record(error, in: capture.uploadDirectory,
        captureID: capture.upload?.captureID ?? id, phase: .begin)
      if UploadError.isPermanent(error) { preparationFailures.insert(id) }
      if case UploadError.missingLocation = error { issues[id] = "Location needed" }
      else {
        issues[id] = "Retry upload"
        await record(error, for: capture)
      }
    }
    return false
  }

  func refresh(_ capture: LocalCapture, reconcile: Bool = false) async {
    let previous = states[capture.id]
    let source = uploaders[capture.id]
    if source == nil && replaced.contains(capture.id) && busy(capture.id) { return }
    let live = await source?.snapshot
    var disk: UploadState?
    if live == nil || (reconcile && live?.uploadComplete != true) {
      let file = capture.uploadDirectory.appendingPathComponent("upload.json")
      disk = await Task.detached(priority: .utility) { try? UploadState.load(from: file) }.value
    }
    guard uploaders[capture.id] === source, states[capture.id] == previous else { return }
    let next = current(live, disk: disk)
    if previous != next {
      if let next {
        let status = next.uploadComplete ? "stored" : next.lastError != nil ? "failed" :
          next.paused == true ? "paused" : "uploading"
        SessionJournal.note(.upload(status), in: capture.directory)
      }
      states[capture.id] = next
      if next?.uploadComplete == true && previous?.uploadComplete != true { uploadRevision += 1 }
      if let next { report(next, for: capture) }
    }
    if !busy(capture.id), let state = states[capture.id] {
      if state.paused == true, let book = UploadRetryBook.load(capture.uploadDirectory),
        book.serverDelay == true, let due = book.nextAttempt, due > now() {
        schedule(book)
        issues[capture.id] = book.unavailable == true ? "Temporarily unavailable" : "Retry upload"
        return
      }
      if state.lastError != nil || state.paused == true {
        if issues[capture.id] == nil { issues[capture.id] = "Retry upload" }
      } else if issues[capture.id] == "Retry upload" {
        issues[capture.id] = nil
      }
    }
  }

  #if os(iOS)
    var recoveryReader: (any MovieSamples)? = MovieReader()
  #else
    var recoveryReader: (any MovieSamples)?
  #endif

  func resumeQueued(root requested: URL = LaunchMode.current.captureRoot, models: ModelQueue) async {
    guard !moving, !Task.isCancelled else { return }
    // Connectivity or the foreground may return during an offline pass.
    guard !resuming else { resumeAgain = requested; return }
    let root = passRoot(requested)
    resuming = true
    defer {
      resuming = false
      if let next = resumeAgain {
        resumeAgain = nil
        Task { await resumeQueued(root: next, models: models) }
      }
    }
    // Inventory excludes unfinished videos. Start the ready uploads while the
    // reader works, including on locked-phone background refreshes.
    let captures = await models.restore(root: root)
    guard root == passRoot(root) else { return }
    uploadRevision += 1
    // Places must also see a failed repair, which has no upload events.
    defer { uploadRevision += 1 }
    guard let recoveryReader else { return await resume(captures) }
    async let ready: Void = resume(captures)
    let restored = await ScanRepair.shared.restore(at: root, reader: recoveryReader)
    await ready
    if !restored.isEmpty { await resume(restored) }
  }

  private func resume(_ captures: [LocalCapture]) async {
    let captures = captures.filter { owns($0) }
    if fixtureAPI == nil && !LaunchMode.current.isUITest {
      let configuration = ServiceConfiguration(defaults: .standard)
      for capture in captures where !capture.interrupted && capture.summary?.recovered != nil && !capture.isSimulated {
        Task.detached(priority: .utility) {
          _ = await RecoveredBuild.shared.submit(capture.directory, configuration: configuration)
        }
      }
    }
    guard !Task.isCancelled else { return }
    // Newest first and side by side (at most four control flows at a time), so an
    // old upload can never hold the one just recorded.
    let order = captures.filter { !$0.interrupted }.map { ($0, Self.recorded($0)) }
      .sorted { $0.1 > $1.1 }.map(\.0)
    // Refill whichever slot completes first, even if the first request hangs.
    var remaining = order.makeIterator()
    let workers = (0..<min(order.count, Self.parallelStarts)).map { _ in
      Task { @MainActor in
        while !Task.isCancelled, let capture = remaining.next() {
          await start(capture, siteName: nil, siteID: nil)
          if Task.isCancelled || !owns(capture) { return }
          if CloudRefineIntent.pending(for: capture) { monitorRefinement(capture) }
        }
      }
    }
    // Expiration stops this pass from claiming more captures. Already started uploads
    // have their own lifetime, including PUTs now owned by the background session.
    await withTaskCancellationHandler {
      for worker in workers { await worker.value }
    } onCancel: {
      for worker in workers { worker.cancel() }
    }
  }

  /// Called only after the product's cost confirmation. Upload completion may be
  /// delivered by URLSession after this screen closes; the intent survives relaunch.
  func requestRefinement(_ capture: LocalCapture) async throws {
    guard owns(capture), !scoped || AccountKeeper.shared.session?.allowsProvider != false else {
      throw APICredentials.CredentialError.unavailable
    }
    if fixtureAPI == nil, credential().isEmpty { throw APICredentials.CredentialError.unavailable }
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
            try await submitRefinement(capture)
            try CloudRefineIntent.complete(for: capture)
            issues[capture.id] = nil
          } catch UploadError.archiveIncomplete {
            // The server refused only the short archive. We started the full upload. The confirmed intent stays:
            // refine again once that archive is stored.
            continue
          } catch { issues[capture.id] = "Retry cloud" }
          return
        }
        if issues[capture.id] != nil { return }
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
      }
    }
  }

  var apiRoot: @MainActor () -> URL? = { ServiceConfiguration(defaults: .standard).apiRoot }

  /// Tell the scan's place how far the bundle upload is (contracts §2), at most every 2 s.
  /// Best effort: a missing route or a failure only skips that sample.
  private var reporters: [String: UploadProgressReporter] = [:]
  private var pendingReports: [String: Task<Void, Never>] = [:]

  private func report(_ state: UploadState, for capture: LocalCapture) {
    let scan = capture.id
    guard fixtureAPI == nil, !LaunchMode.current.isUITest, !state.uploadComplete,
      let scene = ScanVisit.read(capture.directory)?.sceneID else { return }
    let now = ProcessInfo.processInfo.systemUptime
    if !reporters[scan, default: UploadProgressReporter()].due(fraction: state.progress, now: now) {
      // Send the trailing acknowledgement even if the next PUT takes a long time.
      guard pendingReports[scan] == nil, let delay = reporters[scan]?.delay(now: now), delay > 0 else { return }
      pendingReports[scan] = Task { [weak self] in
        try? await Task.sleep(for: .seconds(delay))
        self?.pendingReports[scan] = nil
        if let latest = self?.states[scan] { self?.report(latest, for: capture) }
      }
      return
    }
    let configuration = ServiceConfiguration(defaults: .standard)
    Task.detached(priority: .utility) {
      try? await SceneHTTP.reportUpload(state.progress, confirmedBytes: state.confirmedBytes,
        bytesPerSecond: state.bytesPerSecond, scanID: scan, sceneID: scene, configuration: configuration)
    }
  }

  var credential: @Sendable () -> String = { APICredentials.token }
  var uploadTransport: any APITransport = PhoneHistory.UploadTransport()

  func refineInCloud(_ capture: LocalCapture) async throws {
    do {
      try await submitRefinement(capture)
    } catch UploadError.archiveIncomplete {
      guard issues[capture.id] == nil else { throw UploadError.archiveIncomplete }
      monitorRefinement(capture)
    }
  }

  // A button tap and the durable intent may arrive together. Join any current
  // start, then keep exclusive ownership through the 409 and replacement start.
  private func submitRefinement(_ capture: LocalCapture) async throws {
    let id = capture.id
    if let task = processing[id] { return try await task.value }
    let task = Task { [self] in
      defer { processing[id] = nil }
      await starts[id]?.value
      try await process(capture)
    }
    processing[id] = task
    try await task.value
  }

  private func process(_ capture: LocalCapture) async throws {
    if let fixtureAPI {
      states[capture.id] = try await fixtureAPI.refine(capture)
      return
    }
    guard owns(capture), !scoped || AccountKeeper.shared.session?.allowsProvider != false else {
      throw UploadError.missingCredentials
    }
    guard let base = apiRoot() else { throw UploadError.invalidURL }
    let uploader: BundleUploader
    if let existing = uploaders[capture.id] {
      uploader = existing
    } else {
      uploader = try BundleUploader(
        directory: capture.uploadDirectory, bundle: capture.directory, apiBase: base,
        token: boundToken(capture), transport: boundTransport(capture),
        beginBackgroundTask: Self.beginBackgroundTask)
      attach(uploader, to: capture)
    }
    do {
      try await uploader.refineInCloud()
    } catch UploadError.archiveIncomplete {
      // Persist the button's confirmation before retiring its completed upload.
      try CloudRefineIntent.confirm(for: capture)
      guard await requireFullArchive(capture) else { throw UploadError.invalidState }
      if await attempt(capture, siteName: nil, siteID: nil) { issues[capture.id] = "Retry upload" }
      uploadRevision += 1
      throw UploadError.archiveIncomplete
    }
    states[capture.id] = await uploader.snapshot
    try CloudRefineIntent.complete(for: capture)
  }

  func reconnect(identifier: String, completion: @escaping @MainActor @Sendable () -> Void) async {
    if LaunchMode.current.isUITest {
      completion()
      return
    }
    let root = LaunchMode.current.captureRoot
    let capture = await Task.detached(priority: .utility) {
      try? CaptureInventory.backgroundCapture(at: root, identifier: identifier)
    }.value
    if let capture, owns(capture), let state = capture.upload, let base = apiRoot(),
      state.apiBase == base.absoluteString,
      !replaced.contains(capture.id) || uploaders[capture.id] != nil {
      do {
        let uploader: BundleUploader
        if let existing = uploaders[capture.id] {
          uploader = existing
        } else {
          uploader = try BundleUploader(
            directory: capture.uploadDirectory, bundle: capture.directory, apiBase: base,
            token: boundToken(capture), transport: boundTransport(capture),
            beginBackgroundTask: Self.beginBackgroundTask,
            throughput: { SessionJournal.note(.upload($0), in: capture.directory) })
          attach(uploader, to: capture)
        }
        await uploader.onBackgroundEventsFinished { [weak self] in
          self?.uploadRevision += 1
          completion()
        }
        await uploader.setLivePriority(livePriority)
        return
      } catch {
        UploadDiagnostics.record(error, in: capture.uploadDirectory,
          captureID: state.captureID ?? capture.id, phase: .parts)
      }
    }
    completion()
  }

  /// Whether iOS should be asked to sign windows again while the app is closed.
  var hasUnfinishedUploads: Bool {
    // Backgrounding can beat inventory restore or the first upload.json write.
    resuming || !starts.isEmpty || UploadRefresh.needed(
      states.compactMap { preparationFailures.contains($0.key) ? nil : $0.value })
  }

  nonisolated static func progress(_ state: UploadState?) -> Double {
    state?.progress ?? 0
  }
}

/// The upload state owns an archive once it exists. Before that point a blocked
/// sign-in or site retry can reuse a complete file without staging another copy.
enum PreparedArchive {
  static func ensure(bundle: URL, archive: URL, omitting: [String: String] = [:],
    movieSHA256: String? = nil) throws {
    // The archived manifest omits the mutable lifecycle tail, even for old scans.
    let (metadata, manifest) = try CaptureArchive.transportManifest(bundle: bundle, omitting: omitting, movieSHA256: movieSHA256)
    guard manifest.supported else { throw CaptureError.invalidFile }
    func memberSize(_ bytes: UInt64) -> UInt64 { 512 + (bytes + 511) / 512 * 512 }
    var expected = memberSize(UInt64(metadata.count)) + 1024
    let entries = try CaptureArchive.members(manifest, splitMovie: movieSHA256 != nil) { omitting[$0] == nil }
    for entry in entries { expected += memberSize(entry.bytes) }
    let fm = FileManager.default
    let partial = archive.appendingPathExtension("partial")
    if fm.fileExists(atPath: partial.path) { try fm.removeItem(at: partial) }
    if fm.fileExists(atPath: archive.path) {
      // Ask the file system, not URL resource values: Apple caches those per URL, so a
      // truncated archive could still report its old size and never be rebuilt.
      let size = (try fm.attributesOfItem(atPath: archive.path)[.size] as? NSNumber)?.intValue
      // Different sets of held ranges can yield the same length and manifest.
      if movieSHA256 == nil, size == Int(expected), (try? CaptureArchive.readManifest(from: archive)) == manifest {
        return
      }
      try fm.removeItem(at: archive)
    }
    #if os(iOS)
      let volume = try archive.deletingLastPathComponent().resourceValues(
        forKeys: [.volumeAvailableCapacityForImportantUsageKey])
      if let free = volume.volumeAvailableCapacityForImportantUsage,
        free < Int64(expected) + (manifest.mode == "model" ? 512 << 20 : 0) {
        throw CocoaError(.fileWriteOutOfSpace)
      }
    #endif
    try CaptureArchive.write(bundle: bundle, to: partial, omitting: omitting, movieSHA256: movieSHA256)
    try fm.moveItem(at: partial, to: archive)
  }
}

/// Set when the server lost members a shortened archive left out. Durable, and never
/// cleared: every later preparation of this scan sends the full archive.
enum FullArchive {
  static let marker = "full-archive.required"

  /// Only a first preparation asks the diff. Once upload.json exists its multipart
  /// state owns a fixed archive.
  static func mayOmit(in directory: URL) -> Bool {
    let fm = FileManager.default
    return !fm.fileExists(atPath: directory.appendingPathComponent(marker).path)
      && !fm.fileExists(atPath: directory.appendingPathComponent("upload.json").path)
  }

  /// One same-directory rename commits both the marker and retirement of the
  /// short upload. A kill after it leaves no upload.json to suppress preparation.
  static func require(in directory: URL) throws {
    let fm = FileManager.default
    let destination = directory.appendingPathComponent(marker)
    guard !fm.fileExists(atPath: destination.path) else { throw UploadError.invalidState }
    UploadRetryBook.clear(directory)
    try fm.moveItem(at: directory.appendingPathComponent("upload.json"), to: destination)
    for name in (try? fm.contentsOfDirectory(atPath: directory.path)) ?? []
    where name == "archive.plist" || name == "capture.hexcap" || name == "capture.hexcap.partial"
      || (name.hasPrefix("part") && name.hasSuffix(".body")) {
      try? fm.removeItem(at: directory.appendingPathComponent(name))
    }
  }
}
