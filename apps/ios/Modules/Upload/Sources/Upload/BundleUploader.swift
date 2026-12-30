import Capture
import Foundation
import Networking

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private struct Identifier: Decodable { var id: String }
private struct RemoteFile: Decodable {
  var id: String
  var status: String
  var bytes: UInt64?
  var uploadId: String?
}
private struct PartURL: Decodable {
  var partNumber: Int
  var url: URL
}
private struct Window: Decodable {
  var partSize: UInt64
  var partsTotal: Int
  var parts: [PartURL]
  var expiresIn: Int?
}
struct Begin: Encodable {
  var name: String
  let kind = "video"
  var siteId: UUID?
  var metadata: [String: Double]

  init(name: String, siteId: UUID?, placement: BundlePlacement?, version: Int = 1) {
    self.name = name
    self.siteId = siteId
    metadata =
      placement.map {
        [
          "lat": $0.lat, "lon": $0.lon, "uncertaintyM": $0.uncertaintyM,
          "locationAccuracyM": $0.uncertaintyM,
        ]
      } ?? [:]
    if version == 2 { metadata["bundleVersion"] = 2 }
  }
}
private struct Register: Encodable {
  let partSize = 16 * 1024 * 1024
  let filename = "capture.hexcap"
  let contentType = "application/x-hex-capture"
  var bytes: UInt64
}
private struct Parts: Encodable {
  var firstPartNumber: Int
  let count = UploadState.windowSize
}
private struct Complete: Encodable { var parts: [CompletedPart] }

protocol PartSession: Sendable {
  func activeParts() async throws -> Set<Int>
  func submit(_ request: URLRequest, file: URL, description: String, suspended: Bool)
  func setSuspended(_ value: Bool) async
  func cancelAll()
  /// Cancel the given parts' tasks that have not sent a byte; returns the parts cancelled.
  func cancel(unstarted parts: Set<String>) async -> Set<Int>
}

extension PartSession {
  func cancelAll() {}
  func cancel(unstarted parts: Set<String>) async -> Set<Int> { [] }
}

extension URLSession: PartSession {
  func activeParts() async throws -> Set<Int> {
    let tasks = await withCheckedContinuation { continuation in
      getAllTasks { continuation.resume(returning: $0) }
    }
    return try Set(tasks.filter { $0.state != .completed }.map { task in
      guard let number = task.taskDescription.flatMap(UploadState.partNumber) else { throw UploadError.invalidState }
      return number
    })
  }

  func submit(_ request: URLRequest, file: URL, description: String, suspended: Bool) {
    let task = uploadTask(with: request, fromFile: file)
    task.taskDescription = description
    if !suspended { task.resume() }
  }

  func setSuspended(_ value: Bool) async {
    let tasks = await withCheckedContinuation { continuation in
      getAllTasks { continuation.resume(returning: $0) }
    }
    for task in tasks {
      if value && task.state == .running { task.suspend() }
      if !value && task.state == .suspended { task.resume() }
    }
  }

  func cancelAll() { invalidateAndCancel() }

  func cancel(unstarted parts: Set<String>) async -> Set<Int> {
    let tasks = await withCheckedContinuation { continuation in
      getAllTasks { continuation.resume(returning: $0) }
    }
    var cancelled: Set<Int> = []
    for task in tasks where task.state == .running || task.state == .suspended {
      guard task.countOfBytesSent == 0, let part = task.taskDescription.flatMap(UploadState.partNumber),
        let description = task.taskDescription, parts.contains(description) else { continue }
      task.cancel()
      cancelled.insert(part)
    }
    return cancelled
  }
}

/// One durable archive per instance. Recreate with the same directory/base URL and
/// call resume after relaunch; supply credentials from the app's Keychain each time.
/// API control requests resume on launch/background wake; iOS owns in-flight part PUTs.
public actor BundleUploader {
  private let directory: URL
  private var virtual: VirtualArchive?
  private let apiBase: URL
  private let token: @Sendable () async throws -> String
  private let transport: any APITransport
  private var state: UploadState
  public typealias FinishBackgroundTask = @MainActor @Sendable () -> Void
  private let beginBackgroundTask: @MainActor @Sendable () -> FinishBackgroundTask
  private var background: (any PartSession)?
  private let throughput: @Sendable (String) -> Void
  private var ticker: Task<Void, Never>?
  private let clock: @Sendable () -> Date
  // A daemon task can disappear from getAllTasks before its delegate event runs.
  private var ledger = PartLedger()
  private var livePriority: Bool?
  private var changingPriority = false
  // Cache only unused URLs from the current signer response, never credentials on disk.
  private var spare: [PartURL] = []
  private var expiry: Date?
  private var retrying = false
  private var windowError: UploadError?
  // Runs before each body is written. Tests throw here to fill the disk.
  private var willStage: @Sendable (Int) throws -> Void = { _ in }
  private var phase: UploadDiagnostics.Phase = .begin
  private var abandoned = false
  private var pumping = false
  private var pumpAgain = false
  private var eventsFinished: (@MainActor @Sendable () -> Void)?
  private var eventsSince: Date?

  public init(
    directory: URL, archive: URL? = nil, bundle: URL? = nil, omitting: [String: String] = [:],
    movieSHA256: String? = nil,
    name: String = "Capture", scanID: UUID? = nil,
    placement: BundlePlacementSource = .bundleGPS, siteID: UUID? = nil, apiBase: URL,
    token: @escaping @Sendable () async throws -> String,
    transport: any APITransport = URLSessionAPITransport(),
    beginBackgroundTask: @escaping @MainActor @Sendable () -> FinishBackgroundTask = { {} },
    throughput: @escaping @Sendable (String) -> Void = { NSLog("Upload %@", $0) },
    clock: @escaping @Sendable () -> Date = { Date() }
  ) throws {
    guard
      apiBase.scheme == "https"
        || (apiBase.scheme == "http" && ["localhost", "127.0.0.1"].contains(apiBase.host ?? ""))
    else { throw UploadError.invalidURL }
    self.directory = directory
    self.apiBase = apiBase
    self.token = token
    self.transport = transport
    self.beginBackgroundTask = beginBackgroundTask
    self.clock = clock
    self.throughput = throughput
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let stateURL = directory.appendingPathComponent("upload.json")
    let owned = directory.appendingPathComponent("capture.hexcap")
    if FileManager.default.fileExists(atPath: stateURL.path) {
      state = try UploadState.load(from: stateURL)
      guard state.apiBase == apiBase.absoluteString else { throw UploadError.invalidState }
      if state.virtualArchive == true, !state.uploadComplete {
        guard let bundle else { throw UploadError.changedArchive }
        let source = try VirtualArchive(bundle: bundle, directory: directory)
        guard source.totalBytes == state.totalBytes else { throw UploadError.changedArchive }
        virtual = source
      }
    } else if let bundle {
      let source = try VirtualArchive(bundle: bundle, directory: directory, omitting: omitting, movieSHA256: movieSHA256)
      virtual = source
      state = try UploadState(bundleID: scanID ?? UUID(), name: name, totalBytes: source.totalBytes)
      state.virtualArchive = true
      if source.manifest.recovered != nil { state.recoverySession = UUID() }
      state.apiBase = apiBase.absoluteString
      state.placement = try placement.resolve(manifest: source.manifest, siteID: siteID)
      state.siteID = siteID
      try state.save(to: stateURL)
    } else {
      guard let archive else { throw UploadError.invalidState }
      // The immutable private copy outlives recording folders and background tasks.
      if archive.resolvingSymlinksInPath().standardizedFileURL
        != owned.resolvingSymlinksInPath().standardizedFileURL
      {
        if FileManager.default.fileExists(atPath: owned.path) {
          try FileManager.default.removeItem(at: owned)
        }
        try FileManager.default.copyItem(at: archive, to: owned)
      }
      guard let size = try FileManager.default.attributesOfItem(atPath: owned.path)[.size] as? NSNumber
      else { throw UploadError.changedArchive }
      state = try UploadState(bundleID: scanID ?? UUID(), name: name, totalBytes: size.uint64Value)
      state.apiBase = apiBase.absoluteString
      state.placement = try placement.resolve(archive: owned, siteID: siteID)
      state.siteID = siteID
      try state.save(to: stateURL)
    }
  }

  init(
    directory: URL, apiBase: URL, token: @escaping @Sendable () async throws -> String,
    transport: any APITransport, session: any PartSession,
    beginBackgroundTask: @escaping @MainActor @Sendable () -> FinishBackgroundTask = { {} },
    clock: @escaping @Sendable () -> Date = { Date() },
    willStage: @escaping @Sendable (Int) throws -> Void = { _ in }
  ) async throws {
    try self.init(directory: directory, apiBase: apiBase, token: token, transport: transport,
      beginBackgroundTask: beginBackgroundTask, clock: clock)
    background = session
    self.willStage = willStage
  }

  // One queue observes each uploader, even when no capture screen is visible.
  private nonisolated let changes = AsyncStream<Void>.makeStream(bufferingPolicy: .bufferingNewest(1))
  public nonisolated var updates: AsyncStream<Void> { changes.stream }
  deinit { ticker?.cancel(); changes.continuation.finish() }

  private func logThroughput() {
    guard !abandoned, var meter = state.meter else { return }
    if let line = meter.log(now: clock(), confirmed: state.confirmedBytes,
      parts: state.completed.count, complete: state.uploadComplete) {
      throughput(line)
      state.meter = state.uploadComplete ? nil : meter
    }
    if state.uploadComplete || state.paused == true || state.lastError != nil {
      ticker?.cancel()
      ticker = nil
    } else if ticker == nil {
      ticker = Task { [weak self] in
        while !Task.isCancelled {
          do { try await Task.sleep(for: .seconds(60)) } catch { return }
          await self?.logThroughput()
        }
      }
    }
  }

  public var snapshot: UploadState { state }

  // A byte callback proves liveness only. Storage confirms bytes with the PUT ETag.
  func sent(description: String, bytes: Int64) {
    guard let part = UploadState.partNumber(description), description == state.taskDescription(for: part),
      bytes > 0, ledger.contains(part) else { return }
    ledger.sawProgress(part)
  }
  public var sessionIdentifier: String { state.sessionIdentifier }

  /// Reattach first. Wait for iOS to deliver outstanding ETags before planning a new window.
  /// Retain this uploader until events have drained. No App or UI dependency is needed.
  public func onBackgroundEventsFinished(_ completion: @escaping @MainActor @Sendable () -> Void) {
    if abandoned { Task { @MainActor in completion() }; return }
    let previous = eventsFinished
    if previous == nil { eventsSince = clock() }
    eventsFinished = { previous?(); completion() }
    _ = session()
  }

  private func save() throws {
    guard !abandoned else { throw CancellationError() }
    logThroughput()
    defer { changes.continuation.yield() }
    try state.save(to: directory.appendingPathComponent("upload.json"))
  }

  private func session() -> any PartSession {
    if let background { return background }
    let config: URLSessionConfiguration
    #if os(iOS)
      config = .background(withIdentifier: sessionIdentifier)
      config.sessionSendsLaunchEvents = true
      config.isDiscretionary = false
    #else
      // Linux tests compile the protocol/state; only iOS has durable background PUTs.
      config = .default
    #endif
    config.timeoutIntervalForRequest = 90
    config.httpMaximumConnectionsPerHost = PartLedger.connections
    let delegate = TransferDelegate(
      sent: { [weak self] part, bytes in await self?.sent(description: part, bytes: bytes) },
      completed: { [weak self] part, status, etag, error, response in
        await self?.completed(description: part, status: status, etag: etag, error: error, response: response)
      }, drained: { [weak self] in await self?.drained() })
    let queue = OperationQueue()
    // Serialize delegate bookkeeping and background drain order, independent of PUT concurrency.
    queue.maxConcurrentOperationCount = 1
    let result = URLSession(configuration: config, delegate: delegate, delegateQueue: queue)
    background = result
    return result
  }

  private func request<Response: Decodable, Body: Encodable>(
    _ path: String, method: String, body: Body, as: Response.Type, refine: Bool = false
  ) async throws -> Response {
    var request = URLRequest(url: apiBase.appendingPathComponent(path))
    request.timeoutInterval = 90
    request.httpMethod = method
    if refine { request.setValue("1", forHTTPHeaderField: "X-Hex-Refine") }
    let credential = try await token()
    guard !abandoned else { throw CancellationError() }
    guard !credential.isEmpty else { throw UploadError.missingCredentials }
    request.setValue("Bearer " + credential, forHTTPHeaderField: "Authorization")
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = try JSONEncoder().encode(body)
    let (data, response) = try await transport.data(for: request)
    guard !abandoned else { throw CancellationError() }
    let status = response.statusCode
    guard (200..<300).contains(status) else {
      if status == 409, UploadDiagnostics.code(data) == "archive_incomplete" {
        throw UploadError.archiveIncomplete
      }
      throw UploadError.http(status, detail: UploadDiagnostics.detail(data, credential: credential))
    }
    return try JSONDecoder().decode(Response.self, from: data)
  }

  /// Stop this upload's part PUTs so a dead upload cannot hold the link or wake
  /// the app again. The durable state and archive stay for a manual retry.
  public func abandon() {
    guard !abandoned else { return }
    // Cancellation is asynchronous. This directory may immediately belong to a
    // full replacement using the same part numbers and background identifier.
    abandoned = true
    ticker?.cancel()
    if let completion = eventsFinished {
      eventsFinished = nil
      eventsSince = nil
      Task { @MainActor in completion() }
    }
    background?.cancelAll()
    background = nil
    try? removeStaleBodies(keeping: [])
    ledger.clear()
    changes.continuation.finish()
  }

  /// The per-host connection limit cannot reserve bandwidth for another scan's live room.
  /// Hold already queued PUTs as well as those submitted while the room is active.
  public func setLivePriority(_ active: Bool) async {
    guard !abandoned, !state.uploadComplete, livePriority != active else { return }
    let wasHeld = livePriority == true
    livePriority = active
    guard !changingPriority else { return }
    changingPriority = true
    defer { changingPriority = false }
    let transfers = session()
    var hold = active
    repeat {
      if !hold && wasHeld { await recover() }
      await transfers.setSuspended(hold)
      guard !abandoned, let current = livePriority, current != hold else { return }
      // A room change crossed the session snapshot. Apply the latest choice.
      hold = current
    } while true
  }

  public func resume() async throws {
    guard !abandoned else { throw CancellationError() }
    if state.archiveIncomplete == true { throw UploadError.archiveIncomplete }
    if state.uploadComplete {
      // The old single-part uploader left its final body behind.
      try removeStaleBodies(keeping: [])
      return
    }
    retrying = false
    await recover()
    if livePriority == nil { await setLivePriority(false) }
    try await advance()
  }

  /// advance() waits while parts are outstanding or a wake is draining. A resume re-checks
  /// both against the session so neither wait outlives its callbacks: an overdue drain is
  /// finished here, parts the session lost are signed again, and parts whose URLs would
  /// lapse before they start are cancelled and re-signed now instead of failing later.
  private func recover() async {
    guard !abandoned, !pumping else { return }
    if eventsFinished != nil {
      guard let since = eventsSince, PartLedger.overdue(since: since, now: clock()) else { return }
      await drained()
    }
    guard !abandoned, !pumping, eventsFinished == nil, !state.uploadComplete else { return }
    let session = session()
    let mark = ledger.revision
    guard let active = try? await session.activeParts(), !abandoned,
      !pumping, eventsFinished == nil, ledger.revision == mark else { return }
    // After a relaunch the ledger is empty and advance() adopts the session's tasks.
    if !ledger.idle {
      for part in ledger.reconcile(active: active, now: clock()).sorted() {
        log(UploadError.invalidState, phase: .parts, part: part)
      }
    }
    let stale = PartLedger.stale(active, signedUntil: state.signedUntil ?? [:], now: clock())
    // A cancelled task stays listed until completed() reports it, which re-signs it.
    if !stale.isEmpty { _ = await session.cancel(unstarted: Set(stale.map(state.taskDescription))) }
  }

  private func advance() async throws {
    guard !abandoned, eventsFinished == nil, ledger.idle, !state.uploadComplete else { return }
    if pumping {
      pumpAgain = true
      return
    }
    pumping = true
    defer { pumping = false }
    var retries = 0
    repeat {
      pumpAgain = false
      phase = state.captureID == nil ? .begin : .parts
      var logged = false
      var finish: FinishBackgroundTask?
      do {
        guard !abandoned else { return }
        let session = session()
        let active = try await session.activeParts()
        guard !abandoned else { return }
        // A delegate callback crossed the task snapshot. Take a fresh one.
        if pumpAgain || eventsFinished != nil { continue }
        ledger.adopt(active)
        try removeStaleBodies(keeping: active)
        if !active.isEmpty {
          logThroughput()
          if state.paused == true || state.lastError != nil {
            state.clearInterruption()
            try save()
          }
          return
        }
        if let error = windowError {
          // Re-sign failed PUTs, including expired URLs. Bound retries if a
          // whole fresh window also fails without a single acknowledgement.
          windowError = nil
          if error.permanent || retrying {
            logged = true  // Each PUT was logged at the delegate callback.
            throw error
          }
          retrying = true
        }
        finish = await beginBackgroundTask()
        try await pump(session)
        await finish?()
      } catch {
        if abandoned { await finish?(); return }
        if !logged { log(error, phase: phase) }
        // Reconcile from the durable identifiers, even after a lost /complete reply.
        // Never replay a paid refinement or extend the part-window retry budget.
        let transient: Bool
        if case UploadError.http(let status, _) = error { transient = RetryPolicy.retryable(status: status) }
        else { transient = RetryPolicy.retryable(error) }
        if !logged, transient, retries < RetryPolicy.maximumRetries, !Task.isCancelled {
          await finish?()
          try await Task.sleep(for: RetryPolicy.delay(attempt: retries))
          state.meter?.retries += 1
          retries += 1
          pumpAgain = true
          continue
        }
        state.record(error)
        try? save()
        await finish?()
        throw error
      }
    } while pumpAgain && ledger.idle && !state.uploadComplete
  }

  private func partFile(_ part: Int) -> URL {
    directory.appendingPathComponent("part-\(part).body")
  }

  private func removeStaleBodies(keeping active: Set<Int>) throws {
    let manager = FileManager.default
    for name in try manager.contentsOfDirectory(atPath: directory.path) {
      if name == "part.body" {
        guard active.isEmpty else { continue }  // A PUT from the previous build.
      } else {
        guard name.hasPrefix("part-"), name.hasSuffix(".body"),
          let part = Int(name.dropFirst(5).dropLast(5)), !active.contains(part)
        else { continue }
      }
      try manager.removeItem(at: directory.appendingPathComponent(name))
    }
  }

  /// An explicit, confirmed user action. The server recovers the same job on retries.
  public func refineInCloud() async throws {
    guard state.uploadComplete, let captureID = state.captureID else {
      throw UploadError.invalidState
    }
    let job = try await request(
      "captures/" + captureID + "/process-bundle", method: "POST",
      body: [String: String](), as: Identifier.self, refine: true)
    state.jobID = job.id
    try save()
  }

  private func pump(_ session: any PartSession) async throws {
    let archive = directory.appendingPathComponent("capture.hexcap")
    if virtual == nil {
      guard let size = try FileManager.default.attributesOfItem(atPath: archive.path)[.size] as? NSNumber,
        size.uint64Value == state.totalBytes else { throw UploadError.changedArchive }
    }
    if state.captureID == nil {
      let begin = Begin(
        name: state.name, siteId: state.siteID, placement: state.placement,
        version: try virtual?.manifest.version ?? CaptureArchive.readManifest(from: archive).version)
      let capture = try await request(
        "captures/bundles/" + state.bundleID.uuidString,
        method: "PUT",
        body: begin,
        as: Identifier.self)
      state.captureID = capture.id
      state.clearInterruption()
      try save()
    }
    phase = .parts
    guard let captureID = state.captureID else { throw UploadError.invalidState }
    let capturePath = "captures/" + captureID
    let file = try await request(
      capturePath + "/bundle-upload", method: "PUT",
      body: Register(bytes: state.totalBytes), as: RemoteFile.self)
    guard file.bytes == state.totalBytes else { throw UploadError.changedArchive }
    if let fileID = state.fileID, fileID != file.id { throw UploadError.invalidState }
    state.fileID = file.id
    if file.status != "complete", let upload = file.uploadId {
      state.resumeMultipart(upload)
    }
    // partsCompleted is the highest requested window start minus one, even before any PUT.
    state.clearInterruption()
    if file.status == "complete" { state.storedInCloud = true }
    try save()
    guard !state.uploadComplete else { return }
    let filePath = capturePath + "/files/" + file.id
    let next = state.partSize == nil ? 1 : try state.nextPart()
    guard let next else {
      phase = .complete
      let stored = try await request(
        filePath + "/complete", method: "POST",
        body: Complete(parts: state.completed), as: RemoteFile.self)
      guard stored.bytes == state.totalBytes else { throw UploadError.changedArchive }
      guard stored.id == file.id, stored.status == "complete" else { throw UploadError.invalidState }
      state.storedInCloud = true
      try save()
      return
    }
    spare = []
    // The daemon can drain a bounded batch with the app suspended. During foreground
    // transfers, refill it from the remaining signed URLs without more API round trips.
    var started: Set<Int> = []
    var first: Int? = next
    while let start = first, started.count < PartLedger.stageLimit {
      do {
        started.formUnion(try await startWindow(
          at: start, excluding: started, path: filePath, archive: archive, session: session))
      } catch {
        // Parts already running finish on their own; the next pass signs the rest.
        if started.isEmpty || abandoned { throw error }
        log(error, phase: .parts)
        break
      }
      first = try state.nextWindow(excluding: started).first
    }
  }

  private func startWindow(
    at next: Int, excluding started: Set<Int>, path filePath: String, archive: URL,
    session: any PartSession
  ) async throws -> Set<Int> {
    let window = try await request(
      filePath + "/parts", method: "POST",
      body: Parts(firstPartNumber: next), as: Window.self)
    let plan = try ChunkPlan(totalBytes: state.totalBytes, partSize: window.partSize)
    guard plan.count == window.partsTotal, !window.parts.isEmpty,
      window.parts.count <= UploadState.windowSize,
      next + window.parts.count - 1 <= plan.count
    else { throw UploadError.invalidPlan }
    if let old = state.partSize, old != window.partSize { throw UploadError.invalidPlan }
    for (offset, part) in window.parts.enumerated() {
      guard part.partNumber == next + offset,
        part.url.scheme == "https" || apiBase.host == "localhost" || apiBase.host == "127.0.0.1"
      else { throw UploadError.invalidPlan }
    }
    state.partSize = window.partSize
    let needed = Set(try state.nextWindow(excluding: started))
    let parts = window.parts.filter { needed.contains($0.partNumber) }
    expiry = window.expiresIn.map { clock().addingTimeInterval(TimeInterval($0)) }
    let begun = try stage(parts, plan: plan, archive: archive, session: session)
    spare = window.parts.filter { !begun.contains($0.partNumber) }
    return begun
  }

  private func refill() throws {
    guard !pumping, eventsFinished == nil, windowError == nil,
      ledger.outstanding.count <= PartLedger.connections, !spare.isEmpty,
      let expiry, expiry.timeIntervalSince(clock()) >= PartLedger.refreshMargin,
      let size = state.partSize else { return }
    let needed = Set(try state.nextWindow(excluding: ledger.outstanding))
    let parts = spare.filter { needed.contains($0.partNumber) }
    guard !parts.isEmpty else { return }
    let begun = try stage(parts, plan: ChunkPlan(totalBytes: state.totalBytes, partSize: size),
      archive: directory.appendingPathComponent("capture.hexcap"), session: session())
    spare.removeAll { begun.contains($0.partNumber) }
  }

  /// Returns the parts it started. A nearly full phone sends the bodies that fit; each one
  /// leaves the disk as it finishes, which makes room for the next.
  private func stage(_ parts: [PartURL], plan: ChunkPlan, archive: URL, session: any PartSession) throws -> Set<Int> {
    state.starting(parts.map(\.partNumber), now: clock())
    if let expiry { state.signed(parts.map(\.partNumber), until: expiry) }
    try save()
    // Validate and stage the entire window before starting any of its tasks. No partial
    // window can be running if a short read fails.
    var ready: [PartURL] = []
    do {
      for part in parts {
        let chunk = try plan.chunk(part.partNumber)
        let destination = partFile(part.partNumber)
        try willStage(part.partNumber)
        if let virtual { try virtual.materialize(chunk, destination: destination) }
        else { try Self.materialize(chunk, archive: archive, destination: destination) }
        ready.append(part)
      }
    } catch {
      let fits = UploadPause(error) == .phoneFull ? Set(ready.map(\.partNumber)) : []
      // A failed write can fill the volume even if this window never starts.
      try? removeStaleBodies(keeping: ledger.outstanding.union(fits))
      guard !fits.isEmpty else { throw error }
      log(error, phase: .parts)
    }
    for part in ready {
      var put = URLRequest(url: part.url)
      put.timeoutInterval = 90
      put.httpMethod = "PUT"
      // Never send the API bearer token to the signed object-storage URL.
      ledger.submitted(part.partNumber)
      session.submit(put, file: partFile(part.partNumber),
        description: state.taskDescription(for: part.partNumber), suspended: livePriority == true)
    }
    return Set(ready.map(\.partNumber))
  }

  public static func materialize(_ chunk: UploadChunk, archive: URL, destination: URL) throws {
    try writeBody(destination) { output in
      try copy(archive, offset: chunk.offset, bytes: chunk.bytes, to: output)
    }
  }

  static func writeBody(_ destination: URL, write: (FileHandle) throws -> Void) throws {
    guard FileManager.default.createFile(atPath: destination.path, contents: nil) else {
      throw UploadError.invalidState
    }
    let output = try FileHandle(forWritingTo: destination)
    defer { try? output.close() }
    try output.truncate(atOffset: 0)
    try write(output)
    try output.synchronize()
  }

  static func copy(_ source: URL, offset: UInt64, bytes: UInt64, to output: FileHandle) throws {
    let input = try FileHandle(forReadingFrom: source)
    defer { try? input.close() }
    try input.seek(toOffset: offset)
    var remaining = bytes
    while remaining > 0 {
      let data = try input.read(upToCount: Int(min(remaining, 1024 * 1024))) ?? Data()
      guard !data.isEmpty else { throw UploadError.changedArchive }
      try output.write(contentsOf: data)
      remaining -= UInt64(data.count)
    }
  }

  private func log(
    _ error: any Error, phase: UploadDiagnostics.Phase, part: Int? = nil,
    status: Int? = nil, response: Data? = nil
  ) {
    UploadDiagnostics.record(error, in: directory, captureID: state.captureID ?? directory.lastPathComponent,
      phase: phase, part: part, status: status, response: response)
  }

  func completed(
    description: String?, status: Int, etag: String?, error: (any Error)? = nil, response: Data? = nil
  ) async {
    guard !abandoned else { return }
    guard let description, let part = UploadState.partNumber(description) else {
      log(error ?? UploadError.invalidState, phase: .parts, status: status, response: response)
      state.record(UploadError.invalidState)
      try? save()
      return
    }
    guard description == state.taskDescription(for: part),
      !state.completed.contains(where: { $0.partNumber == part }) else { return }
    ledger.finished(part)
    try? FileManager.default.removeItem(at: partFile(part))
    if error == nil, (200..<300).contains(status), let etag, !etag.isEmpty {
      do {
        try state.acknowledge(part: part, etag: etag, now: clock())
        try save()
        retrying = false
      } catch {
        log(error, phase: .parts, part: part, status: status)
        state.record(error)
        try? save()
        return
      }
    } else {
      let failure: UploadError = (200..<300).contains(status) ? .missingETag : .http(status)
      log(error ?? failure, phase: .parts, part: part, status: status, response: response)
      // Preserve a permanent rejection even if a later PUT times out.
      // A 403 on a signed PUT can mean expiration. API 403s remain permanent.
      if windowError?.permanent != true {
        windowError = error != nil || status == 403 ? .http(0) : failure
      }
    }
    if ledger.idle { try? await advance() }
    else {
      do { try refill() }
      catch {
        // Drain existing tasks before retrying a failed read/write through advance().
        spare = []
        log(error, phase: .parts)
      }
    }
  }

  func drained() async {
    guard let completion = eventsFinished else { return }
    eventsFinished = nil
    eventsSince = nil
    try? await advance()
    // UIKit requires its background-session completion handler on the main thread.
    await completion()
  }
}

/// URLSession calls delegates on one serial queue; chained tasks preserve event order
/// while persisting each ETag before allowing the OS completion handler to run.
private final class TransferDelegate: NSObject, URLSessionDataDelegate, @unchecked Sendable {
  let sent: @Sendable (String, Int64) async -> Void
  let completed: @Sendable (String?, Int, String?, (any Error)?, Data?) async -> Void
  let drained: @Sendable () async -> Void
  private var pending: Task<Void, Never>?
  private var responses: [Int: Data] = [:]
  init(
    sent: @escaping @Sendable (String, Int64) async -> Void,
    completed: @escaping @Sendable (String?, Int, String?, (any Error)?, Data?) async -> Void,
    drained: @escaping @Sendable () async -> Void
  ) {
    self.sent = sent
    self.completed = completed
    self.drained = drained
  }
  func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64,
    totalBytesSent: Int64, totalBytesExpectedToSend: Int64)
  {
    let interval: Int64 = 256 * 1024
    guard bytesSent >= 0, totalBytesSent >= bytesSent,
      let part = task.taskDescription,
      totalBytesSent == totalBytesExpectedToSend ||
        totalBytesSent / interval != (totalBytesSent - bytesSent) / interval else { return }
    let previous = pending
    pending = Task {
      await previous?.value
      await sent(part, totalBytesSent)
    }
  }
  func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
    guard let status = (dataTask.response as? HTTPURLResponse)?.statusCode,
      !(200..<300).contains(status) else { return }
    let id = dataTask.taskIdentifier
    let remaining = 4096 - (responses[id]?.count ?? 0)
    responses[id, default: Data()].append(data.prefix(remaining))
  }
  func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
    let part = task.taskDescription
    let response = task.response as? HTTPURLResponse
    let status = response?.statusCode ?? 0
    let etag = response?.value(forHTTPHeaderField: "ETag")
    let body = responses.removeValue(forKey: task.taskIdentifier)
    let previous = pending
    pending = Task {
      await previous?.value
      await completed(part, status, etag, error, body)
    }
  }
  func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
    let previous = pending
    pending = Task {
      await previous?.value
      await drained()
    }
  }
}
