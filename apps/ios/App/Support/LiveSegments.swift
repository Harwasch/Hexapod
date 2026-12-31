import Capture
import Foundation
import Networking
import enum PhoneTrain.LivePhotoPlan
import Synchronization
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Upload bounded USTARs as recording progresses. Pending work holds only
/// names, movie offsets and at most the latest optional encoded photo.
actor LiveSegments {
  struct Policy: Sendable {
    var maxBytes: UInt64 = 8 << 20
    var batchDelay: Duration = .milliseconds(500)
    var maxPhotoFailures = 5
  }

  /// Written once and never changed after the frame or still that names them lands.
  static func eligible(_ name: String) -> Bool {
    guard CaptureBundleWriter.safeName(name) else { return false }
    if name.hasPrefix("depth_") || name.hasPrefix("smooth_") {
      return name.hasSuffix(DepthCodec.depth.suffix) || name.hasSuffix(DepthCodec.confidence.suffix)
        || name.hasSuffix(".f16") || name.hasSuffix(".f32") || name.hasSuffix(".u8")
    }
    return name.hasPrefix("still_") && name.hasSuffix(".jpg")
  }

  private let bundle: URL
  private let base: URL
  private let token: @Sendable () -> String
  private let transport: any APITransport
  private let control: any APITransport
  private let device: String?
  private let policy: Policy
  private let now: @Sendable () -> ContinuousClock.Instant
  private let sleep: @Sendable (Duration) async throws -> Void
  private var pending: ArraySlice<String> = []
  nonisolated let uplink: ScanUplink
  private let startedAt: ContinuousClock.Instant
  private var advertised = false
  private var abandoned = false
  private var secondsPerByte = 0.0
  private var photoBytes = 0.0
  private var samples = 0
  private var delivered = 0
  private nonisolated let permission = Mutex<Double?>(nil)
  nonisolated var photoRate: Double? { uplink.plan.sharp ? permission.withLock { $0 } : nil }
  nonisolated var acceptsPhotos: Bool { photoRate != nil }
  private var nextPhoto: (items: [Item], body: Data)?
  private var holdUntil: ContinuousClock.Instant?
  private var photoFailures = 0
  private var windowStart: ContinuousClock.Instant?
  private var windowBytes = 0
  private var videoPieces = false
  private var nextPiece: UInt64 = 0
  private struct Retry<Work> {
    let work: Work
    let due: ContinuousClock.Instant
    let delay: Duration

    init(_ work: Work, after delay: Duration, from time: ContinuousClock.Instant) {
      self.work = work
      due = time + delay
      self.delay = min(delay * 2, .seconds(30))
    }
  }
  private struct Delays {
    var depth = Duration.seconds(1)
    var movie = Duration.seconds(1)
  }
  private var depthRetries: [Retry<[Item]>] = []
  private var movieRetries: [Retry<MoviePiece>] = []
  private var retrying: Bool { !depthRetries.isEmpty || !movieRetries.isEmpty }
  private var nextStart: ContinuousClock.Instant?
  private final class Progress: Sendable {
    let last: Mutex<ContinuousClock.Instant>
    init(_ time: ContinuousClock.Instant) { last = Mutex(time) }
  }
  private var active: [UUID: (task: Task<Void, Never>, progress: Progress)] = [:]
  private var wake: Task<Void, Never>?
  private var watcher: Task<Void, Never>?
  var idle: Bool {
    active.isEmpty && wake == nil && pending.isEmpty && !retrying && nextPhoto == nil
  }
  private var stopped = false
  private(set) var sent: [String] = []

  init(bundle: URL, bundleID: UUID, api: URL, token: @escaping @Sendable () -> String,
    transport: any APITransport = URLSessionAPITransport(), control: (any APITransport)? = nil,
    phone: PhoneInstance = .shared,
    policy: Policy = Policy(), uplink: ScanUplink? = nil,
    now: @escaping @Sendable () -> ContinuousClock.Instant = { .now },
    sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) }) {
    self.uplink = uplink ?? ScanUplink(now: now)
    self.bundle = bundle
    base = api.appendingPathComponent("captures/bundles/" + bundleID.uuidString.lowercased() + "/segments")
    self.token = token
    self.transport = transport
    self.control = control ?? transport
    device = PhoneHistory.instance(for: api, using: phone)
    self.policy = policy
    startedAt = now()
    self.now = now
    self.sleep = sleep
  }

  /// The recorder names files once they are complete on disk, with the frame they belong to.
  nonisolated func closed(_ names: [String], frame: CaptureFrame? = nil) {
    let names = names.filter(Self.eligible)
    Task {
      if let frame { await self.track(frame) }
      await self.enqueue(names)
    }
  }

  /// The latest frames with depth, 0.1 s apart. The frame log only travels after Stop, so a
  /// photo carries their poses: a build during the scan can then use their depth too.
  private var recent: [CaptureFrame] = []
  static let recentFrames = 12
  static let maxSidecar = 16_000

  func track(_ frame: CaptureFrame) {
    guard frame.trackingState == "normal", frame.depth != nil else { return }
    if let last = recent.last, frame.timestamp - last.timestamp < 0.1 { return }
    recent.append(frame)
    if recent.count > Self.recentFrames { recent.removeFirst() }
  }

  func enqueue(_ names: [String]) {
    guard !stopped else { return }
    if pending.isEmpty { pending = [] }
    pending.append(contentsOf: names)
    pump()
  }

  /// One replaceable compressed photo. Its frame index references both lossless
  /// planes in the committed log. It never enters the saved bundle or its diff.
  func photo(_ frame: CaptureFrame, jpeg: Data) {
    struct Metadata: Encodable {
      let frame: CaptureFrame
      let sha256: String
      var between: [CaptureFrame]?
    }
    guard acceptsPhotos, !stopped, frame.trackingState == "normal", frame.depth != nil,
      !jpeg.isEmpty, jpeg.count < 8 << 20
    else { return }
    var sidecar = Metadata(frame: frame, sha256: UploadDiff.digest(jpeg),
      between: recent.filter { $0.index != frame.index })
    guard var metadata = try? JSONEncoder().encode(sidecar) else { return }
    if metadata.count > Self.maxSidecar {
      sidecar.between = nil
      guard let bare = try? JSONEncoder().encode(sidecar) else { return }
      metadata = bare
    }
    let stem = String(format: "photo_%08d", frame.index)
    var items: [Item] = []
    var data = Data()
    data.reserveCapacity(jpeg.count + metadata.count + 3072)
    for (name, bytes) in [(stem + ".jpg", jpeg), (stem + ".json", metadata)] {
      let size = UInt64(bytes.count)
      items.append(Item(name: name, bytes: size))
      data += CaptureArchive.header(name: name, size: size)
      data += bytes
      data += Data(count: CaptureArchive.padding(size))
    }
    data += Data(count: 1024)
    guard data.count <= 8 << 20 else { return }
    samples += 1
    photoBytes += (Double(data.count) - photoBytes) / Double(samples)
    updateRate()
    guard acceptsPhotos else { return }
    // Move the referenced planes ahead of unrelated depth without changing
    // the two-member photo segment or duplicating already claimed files.
    if let depth = frame.depth {
      for name in [depth.confidence, depth.file] {
        if let index = pending.firstIndex(of: name) {
          pending.remove(at: index)
          pending.insert(name, at: pending.startIndex)
        }
      }
    }
    nextPhoto = (items, data)
    pump()
  }

  // Reserve up to a quarter of a batch for depth on a constrained link (about ten 100 kB
  // frames). Spend spare capacity on larger batches once the full picker
  // rate fits. A larger individual member can still travel alone.
  private var depthLimit: UInt64 {
    guard advertised, !abandoned, samples > 0 else { return policy.maxBytes }
    let reserve = min(Double(policy.maxBytes) / 4, photoBytes / 2)
    let spare = 1 / (secondsPerByte * LivePhotoPlan.targetRate) - photoBytes
    return UInt64(min(Double(policy.maxBytes), max(reserve, spare)))
  }

  private func measured(bytes: Int, took: Duration) {
    guard advertised, !stopped, !abandoned else { return }
    // Include registration and completion in the cost. Smooth over recent
    // uploads so that changes in link speed also reach the picker.
    let seconds: Double = took / .seconds(1)
    let cost = seconds / Double(bytes)
    // A slowdown affects the next pick immediately. Ease back up after
    // recovery so one unusually fast request cannot spend the whole budget.
    secondsPerByte = max(cost, (3 * secondsPerByte + cost) / 4)
    updateRate()
  }

  private func updateRate() {
    // The first depth transfer measures the link. Encode one local candidate
    // to price an alternating pair before spending any bytes on JPEGs.
    var rate = LivePhotoPlan.targetRate
    if samples > 0 {
      let cost = secondsPerByte * (photoBytes + Double(depthLimit))
      rate = min(rate, 1 / cost)
    }
    // Stop is manual. Plan against the same four minutes as the picker.
    let remaining = LivePhotoPlan.seconds - startedAt.duration(to: now()) / .seconds(1)
    if delivered < LivePhotoPlan.minimum,
      Double(LivePhotoPlan.minimum - delivered) > rate * remaining {
      // A later, faster batch can make the remaining set viable again.
      clearPhotos()
      return
    }
    uplink.budget.withLock { $0.sharpBytesPerSecond = rate * photoBytes }
    permission.withLock { $0 = rate }
  }

  private func clearPhotos() {
    uplink.budget.withLock { $0.sharpBytesPerSecond = 0 }
    permission.withLock { $0 = nil }
    nextPhoto = nil
  }

  /// Stop closes admission before cancelling. Await every task that can still
  /// read the movie. Only a completed server promise can shorten the archive.
  func stop() async {
    stopped = true
    clearPhotos()
    pending.removeAll()
    depthRetries.removeAll()
    movieRetries.removeAll()
    wake?.cancel()
    watcher?.cancel()
    let tasks = active.values.map(\.task)
    for task in tasks { task.cancel() }
    for task in tasks { await task.value }
  }

  private func wakeAfter(_ delay: Duration) {
    guard wake == nil else { return }
    wake = Task {
      do { try await sleep(delay) } catch { wake = nil; return }
      wake = nil
      pump(flush: true)
    }
  }

  private func readyMovie() -> MoviePiece? {
    guard videoPieces, policy.maxBytes >= MoviePiece.size + 1536,
      let info = try? FileManager.default.attributesOfItem(atPath: bundle.appendingPathComponent("rgb.mov").path),
      info[.type] as? FileAttributeType == .typeRegular,
      let length = (info[.size] as? NSNumber)?.uint64Value,
      nextPiece < MoviePiece.readyCount(length: length) else { return nil }
    return MoviePiece(index: nextPiece, length: length)
  }

  private func pump(flush: Bool = false) {
    guard !stopped else { return }
    let plan = uplink.plan
    // A tighter budget controls admission only. Stop, critical heat, a lost
    // path or ten seconds without forward progress can interrupt a transfer.
    let suspend = plan.stopped || !uplink.pathSatisfied.withLock { $0 }
    let time = now()
    for job in active.values {
      let stalled = job.progress.last.withLock { time - $0 >= .seconds(10) }
      if suspend || stalled { job.task.cancel() }
    }
    if let holdUntil, holdUntil > time {
      wakeAfter(time.duration(to: holdUntil))
      return
    }
    if !plan.sharp { nextPhoto = nil }
    guard !suspend, plan.depth else {
      if !pending.isEmpty { wakeAfter(.seconds(1)) }
      return
    }
    while active.count < plan.uploads {
      if plan.pacing != nil, let nextStart, nextStart > now() {
        wakeAfter(min(.seconds(1), now().duration(to: nextStart)))
        return
      }
      var batch: [Item]
      var photo: Data?
      var delays = Delays()
      if let waiting = nextPhoto, plan.sharp {
        nextPhoto = nil
        photo = waiting.body
        batch = waiting.items
      } else if let index = depthRetries.firstIndex(where: { $0.due <= now() }) {
        let retry = depthRetries.remove(at: index)
        batch = retry.work
        delays.depth = retry.delay
      } else {
        // Depth may arrive continuously. Give a due range first claim on any
        // spare space after depth, even when a new range is also ready.
        let index = plan.movie ? movieRetries.firstIndex { $0.due <= now() } : nil
        let movie = plan.movie ? (index.map { movieRetries[$0].work } ?? readyMovie()) : nil
        guard !pending.isEmpty || movie != nil else { return }
        // Coalesce sparse frame callbacks. A backlog or a ready movie never
        // waits for another batch, even while other puts are still running.
        if !flush && movie == nil && pending.count < 16 {
          wakeAfter(policy.batchDelay)
          return
        }
        batch = take(limit: min(UInt64(plan.maxBytes), depthLimit))
        if let movie, pending.isEmpty, Self.wireSize(batch) + movie.bytes + 512 <= policy.maxBytes,
          batch.count < 512 {
          batch.append(Item(name: movie.name, bytes: movie.bytes, piece: movie))
          if let index {
            delays.movie = movieRetries.remove(at: index).delay
          } else {
            nextPiece += 1
          }
        }
        guard !batch.isEmpty else { return }
      }
      let id = UUID()
      if let rate = plan.pacing {
        nextStart = now() + .seconds(Double(Self.wireSize(batch)) / rate)
      } else { nextStart = nil }
      if windowStart == nil { windowStart = now() }
      let progress = Progress(now())
      let task = Task { [batch, photo, delays] in
        await transfer(id: id, batch: batch, photo: photo, delays: delays, progress: progress)
      }
      active[id] = (task, progress)
      watch()
    }
  }

  /// Watch active transfers and wake retries even when no new frames arrive.
  private func watch() {
    guard watcher == nil else { return }
    watcher = Task {
      defer { watcher = nil }
      while !stopped && (!active.isEmpty || retrying) {
        do { try await Task.sleep(for: .milliseconds(200)) } catch { return }
        pump()
      }
    }
  }

  private static func wireSize(_ batch: [Item]) -> UInt64 {
    batch.reduce(1024) { $0 + 512 + $1.bytes + UInt64(CaptureArchive.padding($1.bytes)) }
  }

  private func transfer(id: UUID, batch: [Item], photo: Data?, delays: Delays,
    progress: Progress) async {
    defer {
      active[id] = nil
      if active.isEmpty {
        windowStart = nil
        windowBytes = 0
      }
      pump()
    }
    let began = now()
    do {
      try Task.checkCancellation()
      let bytes = try await send(batch, body: photo, progress: progress)
      try Task.checkCancellation()
      guard !stopped else { return }
      sent += batch.map(\.name)
      if photo != nil { delivered += 1; photoFailures = 0 }
      // Sum completions over a common busy window, not per-lane rates
      // multiplied by the number of tasks left at the instant one finishes.
      windowBytes += bytes
      let took = (windowStart ?? began).duration(to: now())
      let elapsed: Double = took / .seconds(1)
      if elapsed >= 1 || (active.count == 1 && elapsed > 0) {
        measured(bytes: windowBytes, took: took)
        let rate = Double(windowBytes) / elapsed
        uplink.budget.withLock { $0.goodput(bytesPerSecond: rate) }
        windowBytes = 0
        windowStart = now()
      }
    } catch {
      guard !stopped else { return }
      if photo == nil {
        // A mixed segment may now be on cellular. Retry its depth independently.
        // Retain only file references and register a fresh UUID on every send.
        let time = now()
        if let movie = batch.last?.piece {
          movieRetries.append(Retry(movie, after: delays.movie, from: time))
        }
        let depth = batch.filter { $0.piece == nil }
        if !depth.isEmpty {
          depthRetries.append(Retry(depth, after: delays.depth, from: time))
        }
      }
      guard !Task.isCancelled else { return }
      if let outage = error as? UploadOutage {
        let seconds = min(UploadRetryBook.cap, Double(outage.seconds ?? 1))
        holdUntil = now() + .seconds(max(1, seconds))
        if let photo, nextPhoto == nil { nextPhoto = (batch, photo) }
        return
      }
      uplink.budget.withLock { $0.failed() }
      if photo != nil {
        photoFailures += 1
        if photoFailures >= policy.maxPhotoFailures {
          abandoned = true
          clearPhotos()
        }
      }
    }
  }

  private struct Item {
    let name: String
    let bytes: UInt64
    var piece: MoviePiece?
  }

  /// The live photo reader looks up both depth planes in a single segment.
  /// Keep adjacent members of one exposure together even at a batch boundary.
  private func take(limit: UInt64) -> [Item] {
    var batch: [Item] = []
    var total: UInt64 = 1024
    while let name = pending.first {
      let stem = name.prefix { $0 != "." }
      let names = pending.prefix(2).prefix { $0.prefix { $0 != "." } == stem }
      let group = names.compactMap { path -> Item? in
        guard Self.eligible(path),
          let info = try? FileManager.default.attributesOfItem(atPath: bundle.appendingPathComponent(path).path),
          info[.type] as? FileAttributeType == .typeRegular,
          let size = (info[.size] as? NSNumber)?.uint64Value, size > 0, size <= policy.maxBytes
        else { return nil }
        return Item(name: path, bytes: size)
      }
      let bytes = Self.wireSize(group) - 1024
      if !batch.isEmpty && (total + bytes > limit || batch.count + group.count > 512) { break }
      pending.removeFirst(names.count)
      guard total + bytes <= policy.maxBytes else { continue }
      total += bytes
      batch.append(contentsOf: group)
    }
    return batch
  }

  struct Refused: Error { let status: Int }
  private struct Member: Codable { let path: String; let bytes: UInt64 }
  private struct Begin: Encodable { let members: [Member]; let bytes: UInt64 }
  private struct Part: Decodable { let partNumber: Int; let url: String? }
  private struct Window: Decodable { let parts: [Part] }
  private struct Segment: Decodable { let status: String; let videoPieces: Bool? }
  private struct Started: Decodable { let segment: Segment; let upload: Window? }
  private struct Done: Encodable { let parts: [Finished] }
  private struct Finished: Encodable { let partNumber: Int; let etag: String }

  static func body(_ names: [(String, UInt64)], in bundle: URL) throws -> Data {
    try body(names.map { Item(name: $0.0, bytes: $0.1) }, in: bundle)
  }

  private static func body(_ batch: [Item], in bundle: URL) throws -> Data {
    var data = Data()
    data.reserveCapacity(Int(wireSize(batch)))
    for item in batch {
      let name = item.name, bytes = item.bytes
      let file: Data
      if let piece = item.piece {
        let movie = try FileHandle(forReadingFrom: bundle.appendingPathComponent("rgb.mov"))
        defer { try? movie.close() }
        file = try piece.read(from: movie)
      } else {
        guard eligible(name) else { throw CaptureError.invalidFile }
        file = try Data(contentsOf: bundle.appendingPathComponent(name), options: .mappedIfSafe)
      }
      guard UInt64(file.count) == bytes else { throw CaptureError.invalidFile }
      data += CaptureArchive.header(name: name, size: bytes)
      data += file
      data += Data(count: CaptureArchive.padding(bytes))
    }
    data += Data(count: 1024)
    return data
  }

  private func send(_ batch: [Item], body: Data?, progress: Progress) async throws -> Int {
    let advanced: @Sendable () -> Void = { [now] in progress.last.withLock { $0 = now() } }

    let payload = try body ?? Self.body(batch, in: bundle)
    let url = base.appendingPathComponent(UUID().uuidString.lowercased())
    var begin = SceneHTTP.request(url, token: token(), method: "PUT")
    begin.setValue("application/json", forHTTPHeaderField: "Content-Type")
    begin.setValue(device, forHTTPHeaderField: PhoneHistory.header)
    begin.httpBody = try JSONEncoder().encode(Begin(
      members: batch.map { Member(path: $0.name, bytes: $0.bytes) }, bytes: UInt64(payload.count)))
    let (started, beginReply) = try await control.data(for: begin, onProgress: advanced)
    advanced()
    try Self.check(beginReply.statusCode)
    let reply = try JSONDecoder().decode(Started.self, from: started)
    if reply.segment.videoPieces == true { videoPieces = true }
    if !stopped, !abandoned {
      advertised = beginReply.value(forHTTPHeaderField: "X-Hex-Phone-Photos") == "1"
      if !advertised {
        clearPhotos()
        if body != nil { throw Refused(status: 409) }
      }
    }
    if reply.segment.status == "complete" { return payload.count }
    guard let part = reply.upload?.parts.first, reply.upload?.parts.count == 1,
      let target = part.url.flatMap(URL.init(string:)) else { throw URLError(.badServerResponse) }
    try Task.checkCancellation()
    // A presigned URL: no bearer and no phone id.
    var put = URLRequest(url: target)
    put.httpMethod = "PUT"
    put.timeoutInterval = 60
    if batch.last?.piece != nil {
      put.allowsCellularAccess = uplink.budget.withLock { $0.allowCellular }
    }
    put.httpBody = payload
    let (_, putReply) = try await transport.data(for: put, onProgress: advanced)
    advanced()
    guard (200..<300).contains(putReply.statusCode),
      let etag = putReply.value(forHTTPHeaderField: "ETag"), !etag.isEmpty
    else { throw URLError(.badServerResponse) }
    try Task.checkCancellation()
    var done = SceneHTTP.request(url.appendingPathComponent("complete"), token: token())
    done.setValue(device, forHTTPHeaderField: PhoneHistory.header)
    done.httpBody = try JSONEncoder().encode(Done(parts: [Finished(partNumber: part.partNumber, etag: etag)]))
    let (_, doneReply) = try await control.data(for: done, onProgress: advanced)
    try Self.check(doneReply.statusCode)
    return payload.count
  }

  private static func check(_ status: Int) throws {
    if (200..<300).contains(status) { return }
    // A malformed or conflicting segment never succeeds; anything else may.
    if [400, 409, 413, 422].contains(status) { throw Refused(status: status) }
    throw URLError(.badServerResponse)
  }
}
