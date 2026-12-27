import Capture
import Foundation
import Networking
import enum PhoneTrain.LivePhotoPlan
import Synchronization
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// No double streaming. While the scan records, finished archive members (raw and
/// legacy smoothed depth with confidence, model stills) go up as small USTAR segments through
/// a one-part multipart upload, so after Stop the upload diff reports them held and the
/// archive leaves them out. Video, the frame log and anything still growing wait for Stop.
///
/// The live preview has priority: one upload in flight at most, then an idle gap as long
/// as the upload took, so a slow link leaves more for after Stop rather than starving the
/// preview. Archive bytes are read from disk per segment. Only the latest optional
/// compressed photo waits in memory, outside the archive.
/// Any failure only means a member travels in the archive as before.
///
/// `PUT /captures/bundles/{bundleId}/segments/{segmentId}` with `{members, bytes}`,
/// then the part PUT, then `POST .../complete` with `{parts: [{partNumber, etag}]}`.
actor LiveSegments {
  struct Policy: Sendable {
    /// One part, well under the server's 8 MiB segment cap.
    var maxBytes: UInt64 = 4 << 20
    /// Wait this long after the first pending member, so a segment carries several.
    var batchDelay: Duration = .seconds(1)
    /// Share of time spent uploading. 0.5 idles as long as each upload took.
    var duty = 0.5
    /// Consecutive failures before giving up for this scan.
    var maxFailures = 5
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
  private let device: String?
  private let policy: Policy
  private let now: @Sendable () -> ContinuousClock.Instant
  private let sleep: @Sendable (Duration) async throws -> Void
  private var pending: [String] = []
  nonisolated let phoneOptedIn: Bool
  private let startedAt: ContinuousClock.Instant
  private var advertised = false
  private var abandoned = false
  private var secondsPerByte = 0.0
  private var photoBytes = 0.0
  private var samples = 0
  private var delivered = 0
  private nonisolated let permission = Mutex<Double?>(nil)
  nonisolated var photoRate: Double? { permission.withLock { $0 } }
  nonisolated var acceptsPhotos: Bool { photoRate != nil }
  private var nextPhoto: (items: [Item], body: Data)?
  private var photoFailures = 0
  private var worker: Task<Void, Never>?
  private var stopped = false
  private var failures = 0
  private(set) var sent: [String] = []

  init(bundle: URL, bundleID: UUID, api: URL, token: @escaping @Sendable () -> String,
    transport: any APITransport = URLSessionAPITransport(), phone: PhoneInstance = .shared,
    policy: Policy = Policy(), photos: Bool = false,
    now: @escaping @Sendable () -> ContinuousClock.Instant = { .now },
    sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) }) {
    phoneOptedIn = photos
    self.bundle = bundle
    base = api.appendingPathComponent("captures/bundles/" + bundleID.uuidString.lowercased() + "/segments")
    self.token = token
    self.transport = transport
    device = PhoneHistory.instance(for: api, using: phone)
    self.policy = policy
    startedAt = now()
    self.now = now
    self.sleep = sleep
  }

  /// The recorder names files once they are complete on disk.
  nonisolated func closed(_ names: [String]) {
    let names = names.filter(Self.eligible)
    guard !names.isEmpty else { return }
    Task { await self.enqueue(names) }
  }

  func enqueue(_ names: [String]) {
    guard !stopped else { return }
    pending += names
    if worker == nil { worker = Task { await self.run() } }
  }

  /// One replaceable compressed photo. Its frame index references both lossless
  /// planes in the committed log. It never enters the saved bundle or its diff.
  func photo(_ frame: CaptureFrame, jpeg: Data) {
    struct Metadata: Encodable {
      let frame: CaptureFrame
      let sha256: String
    }
    guard acceptsPhotos, !stopped, frame.trackingState == "normal", frame.depth != nil,
      !jpeg.isEmpty, jpeg.count < 8 << 20,
      let metadata = try? JSONEncoder().encode(Metadata(frame: frame, sha256: UploadDiff.digest(jpeg)))
    else { return }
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
    nextPhoto = (items, data)
    if worker == nil { worker = Task { await self.run() } }
  }

  // Reserve up to 1 MiB for depth on a constrained link (about ten 100 kB
  // frames). Spend spare capacity on larger batches once the full picker
  // rate fits. A larger individual member can still travel alone.
  private var depthLimit: UInt64 {
    guard acceptsPhotos, samples > 0 else { return policy.maxBytes }
    let reserve = min(Double(policy.maxBytes) / 4, photoBytes / 2)
    let spare = policy.duty / (secondsPerByte * LivePhotoPlan.targetRate) - photoBytes
    return UInt64(min(Double(policy.maxBytes), max(reserve, spare)))
  }

  private func measured(bytes: Int, took: Duration) {
    guard advertised, !stopped, !abandoned else { return }
    // Include registration and completion in the cost. Smooth over recent
    // uploads so that changes in link speed also reach the picker.
    let seconds: Double = took / .seconds(1)
    let cost = seconds / Double(bytes)
    secondsPerByte = secondsPerByte == 0 ? cost : (3 * secondsPerByte + cost) / 4
    updateRate()
  }

  private func updateRate() {
    // The first depth transfer measures the link. Encode one local candidate
    // to price an alternating pair before spending any bytes on JPEGs.
    var rate = LivePhotoPlan.targetRate
    if samples > 0 {
      let cost = secondsPerByte * (photoBytes + Double(depthLimit))
      rate = min(rate, policy.duty / cost)
    }
    // Stop is manual. Plan against the same four minutes as the picker.
    let remaining = LivePhotoPlan.seconds - startedAt.duration(to: now()) / .seconds(1)
    if delivered < LivePhotoPlan.minimum,
      Double(LivePhotoPlan.minimum - delivered) > rate * remaining {
      abandoned = true
      clearPhotos()
      return
    }
    permission.withLock { $0 = rate }
  }

  private func clearPhotos() {
    permission.withLock { $0 = nil }
    nextPhoto = nil
  }

  /// Stop. An unfinished segment is simply not held, so its members travel in the archive.
  func stop() async {
    stopped = true
    clearPhotos()
    pending.removeAll()
    let running = worker
    running?.cancel()
    await running?.value
  }

  private func run() async {
    defer {
      worker = nil
      if stopped { clearPhotos() }
    }
    while !stopped, !pending.isEmpty || nextPhoto != nil {
      if nextPhoto == nil {
        do { try await sleep(policy.batchDelay) } catch { return }
      }
      // Separate from archive promises. Never retry a stale view or charge
      // its failure to depth. Only depth can catch up in the archive.
      if let photo = nextPhoto {
        nextPhoto = nil
        let began = now()
        do {
          let bytes = try await send(photo.items, body: photo.body)
          sent += photo.items.map(\.name)
          delivered += 1
          measured(bytes: bytes, took: began.duration(to: now()))
          photoFailures = 0
        } catch {
          photoFailures += 1
          if photoFailures >= policy.maxFailures {
            abandoned = true
            clearPhotos()
          }
        }
        let took = began.duration(to: now())
        do { try await sleep(took * ((1 - policy.duty) / policy.duty)) } catch { return }
        // A new photo arriving during the send or idle gap waits for depth.
      }
      let batch = take()
      guard !batch.isEmpty, !stopped else { continue }
      let began = now()
      do {
        let bytes = try await send(batch)
        failures = 0
        sent += batch.map(\.name)
        let took = began.duration(to: now())
        measured(bytes: bytes, took: took)
        try await sleep(took * ((1 - policy.duty) / policy.duty))
      } catch is CancellationError {
        return
      } catch is Refused {
        // The server will never take this exact segment. Those members travel at Stop.
      } catch {
        if Task.isCancelled || stopped { return }
        failures += 1
        guard failures < policy.maxFailures else {
          stopped = true
          pending.removeAll()
          return
        }
        pending.insert(contentsOf: batch.map(\.name), at: 0)
        do { try await sleep(.seconds(1 << min(failures, 5))) } catch { return }
      }
    }
  }

  private struct Item {
    let name: String
    let bytes: UInt64
  }

  /// The longest prefix of pending members that fits one segment. A file that is gone
  /// or too large for any segment is dropped here and travels in the archive.
  private func take() -> [Item] {
    var batch: [Item] = []
    let limit = depthLimit
    var total: UInt64 = 1024
    while let name = pending.first {
      guard let size = (try? FileManager.default.attributesOfItem(
        atPath: bundle.appendingPathComponent(name).path)[.size] as? NSNumber)?.uint64Value, size > 0
      else { pending.removeFirst(); continue }
      let member = 512 + (size + 511) / 512 * 512
      if !batch.isEmpty, total + member > limit { break }
      if total + member > policy.maxBytes { pending.removeFirst(); continue }
      total += member
      batch.append(Item(name: name, bytes: size))
      pending.removeFirst()
    }
    return batch
  }

  struct Refused: Error { let status: Int }
  private struct Member: Codable { let path: String; let bytes: UInt64 }
  private struct Begin: Encodable { let members: [Member]; let bytes: UInt64 }
  private struct Part: Decodable { let partNumber: Int; let url: String? }
  private struct Window: Decodable { let parts: [Part] }
  private struct Segment: Decodable { let status: String }
  private struct Started: Decodable { let segment: Segment; let upload: Window? }
  private struct Done: Encodable { let parts: [Finished] }
  private struct Finished: Encodable { let partNumber: Int; let etag: String }

  static func body(_ names: [(String, UInt64)], in bundle: URL) throws -> Data {
    var data = Data()
    for (name, bytes) in names {
      let file = try Data(contentsOf: bundle.appendingPathComponent(name), options: .mappedIfSafe)
      guard UInt64(file.count) == bytes else { throw CaptureError.invalidFile }
      data += CaptureArchive.header(name: name, size: bytes)
      data += file
      data += Data(count: CaptureArchive.padding(bytes))
    }
    data += Data(count: 1024)
    return data
  }

  private func send(_ batch: [Item], body: Data? = nil) async throws -> Int {
    let payload = try body ?? Self.body(batch.map { ($0.name, $0.bytes) }, in: bundle)
    let url = base.appendingPathComponent(UUID().uuidString.lowercased())
    var begin = SceneHTTP.request(url, token: token(), method: "PUT")
    begin.setValue("application/json", forHTTPHeaderField: "Content-Type")
    begin.setValue(device, forHTTPHeaderField: PhoneHistory.header)
    begin.httpBody = try JSONEncoder().encode(Begin(
      members: batch.map { Member(path: $0.name, bytes: $0.bytes) }, bytes: UInt64(payload.count)))
    let (started, beginReply) = try await transport.data(for: begin)
    try Self.check(beginReply.statusCode)
    let reply = try JSONDecoder().decode(Started.self, from: started)
    if phoneOptedIn, !stopped, !abandoned {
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
    put.httpBody = payload
    let (_, putReply) = try await transport.data(for: put)
    guard (200..<300).contains(putReply.statusCode),
      let etag = putReply.value(forHTTPHeaderField: "ETag"), !etag.isEmpty
    else { throw URLError(.badServerResponse) }
    try Task.checkCancellation()
    var done = SceneHTTP.request(url.appendingPathComponent("complete"), token: token())
    done.setValue(device, forHTTPHeaderField: PhoneHistory.header)
    done.httpBody = try JSONEncoder().encode(Done(parts: [Finished(partNumber: part.partNumber, etag: etag)]))
    let (_, doneReply) = try await transport.data(for: done)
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
