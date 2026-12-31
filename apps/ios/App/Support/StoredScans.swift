import Capture
import Foundation
import Networking
import Upload
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Written before the first raw file goes, so a kill halfway leaves a stored scan that
/// is still being cleared, never a damaged one.
struct StoredScan: Codable, Equatable, Sendable {
  static let file = "stored.json"
  let captureID: UUID
  let bytes: UInt64

  static func read(_ directory: URL) -> Self? {
    guard let data = try? ScanMetadata.read(directory.appendingPathComponent(file), limit: 4 << 10) else { return nil }
    return try? JSONDecoder().decode(Self.self, from: data)
  }
}

/// Frees the raw files of scans the server holds in full. What stays is what Places
/// shows: the record, name, place, poster and the small surface.
enum StoredScans {
  /// The scan's own index. Everything else in the manifest is in the archive.
  private static let kept: Set<String> = ["manifest.json", "capture-info.json", "place.json",
    "stills.json", "area.json", StoredScan.file]
  static let viewLifetime: TimeInterval = 24 * 60 * 60

  /// The upload, when it is finished as far as this phone knows. The server decides.
  static func candidate(_ capture: LocalCapture, api: URL) -> UUID? {
    guard !capture.quarantined, !capture.interrupted, !capture.freed, !capture.isSimulated,
      let upload = capture.upload, upload.uploadComplete, upload.lastError == nil,
      upload.archiveIncomplete != true, upload.apiBase == api.absoluteString,
      !CloudRefineIntent.pending(for: capture) else { return nil }
    // Recovery may have left the only copy of omitted recording data here.
    guard let summary = capture.summary ?? capture.manifest.map(CaptureSummary.init),
      summary.recovered == nil else { return nil }
    return upload.captureID.flatMap(UUID.init(uuidString:))
  }

  /// Raw recording, staged upload bytes and unfinished phone work. Idempotent.
  static func clear(_ capture: LocalCapture) {
    guard capture.freed, let manifest = capture.manifest, manifest.recovered == nil else { return }
    let fm = FileManager.default
    func remove(_ url: URL) {
      guard fm.fileExists(atPath: url.path) else { return }
      do { try fm.removeItem(at: url) }
      catch { NSLog("Stored scan %@ kept a file: %@", capture.id, ModelDiagnostics.reason(error)) }
    }
    for file in manifest.files where !kept.contains(file.path)
      && !CaptureManifest.mutableMembers.contains(file.path) && CaptureBundleWriter.safeName(file.path) {
      remove(capture.directory.appendingPathComponent(file.path))
    }
    for name in (try? fm.contentsOfDirectory(atPath: capture.uploadDirectory.path)) ?? []
    where name == "Previous" || name == "archive.plist" || name.hasPrefix("capture.hexcap")
      || (name.hasPrefix("part") && name.hasSuffix(".body")) {
      remove(capture.uploadDirectory.appendingPathComponent(name))
    }
    let sidecars = ScanSidecars(capture: capture.directory)
    for name in ["coverage.jsonl", "checkpoints", "building.usdz", "area"] {
      remove(sidecars.directory.appendingPathComponent(name))
    }
  }

  /// Downloads for viewing come back from the server, so they need not outlive a day.
  static func clearViews(_ capture: LocalCapture, now: Date = Date()) {
    guard capture.freed else { return }
    let fm = FileManager.default
    let folder = ScanSidecars(capture: capture.directory).directory
    for name in (try? fm.contentsOfDirectory(atPath: folder.path)) ?? []
    where name == "splat.lod" || name.hasSuffix("-splat.ply") || name.hasSuffix("-model.glb") {
      let url = folder.appendingPathComponent(name)
      guard let changed = try? fm.attributesOfItem(atPath: url.path)[.modificationDate] as? Date,
        now.timeIntervalSince(changed) > viewLifetime else { continue }
      try? fm.removeItem(at: url)
    }
  }
}

extension LocalCapture {
  /// The raw files are gone from this phone because the server holds them.
  var freed: Bool { !quarantined && StoredScan.read(directory) != nil }
}

extension SceneHTTP {
  static let storedBatch = 25

  /// Archive sizes of the scans the server holds every byte of right now.
  static func stored(_ captures: [UUID], configuration: ServiceConfiguration,
    transport: any APITransport = URLSessionAPITransport(), instanceID: String? = nil) async throws -> [UUID: UInt64] {
    guard let root = configuration.sceneRoot, !configuration.writeToken.isEmpty,
      let phone = instanceID ?? PhoneHistory.instance(for: root) else { throw URLError(.userAuthenticationRequired) }
    struct Query: Encodable { let captureIds: [UUID] }
    struct Reply: Decodable {
      struct Row: Decodable { let captureId: UUID; let bytes: UInt64 }
      let captures: [Row]
    }
    let url = root.deletingLastPathComponent().appendingPathComponent("places/phone/stored")
    var post = request(url, token: configuration.writeToken)
    post.setValue(phone, forHTTPHeaderField: PhoneHistory.header)
    post.httpBody = try JSONEncoder().encode(Query(captureIds: captures))
    let data = try await grant(post, expected: 200, transport: transport)
    let reply = try JSONDecoder().decode(Reply.self, from: data)
    return Dictionary(reply.captures.map { ($0.captureId, $0.bytes) }, uniquingKeysWith: { first, _ in first })
  }
}

/// Runs whenever the app is open and an upload pass ends. One pass at a time.
@MainActor final class StoredScanSweep {
  static let shared = StoredScanSweep()
  typealias Confirm = @Sendable ([UUID]) async throws -> [UUID: UInt64]

  /// Screens reading a scan's raw files right now.
  private var open: [String: Int] = [:]
  private var running = false
  private var again = false

  func hold(_ id: String) { open[id, default: 0] += 1 }
  func release(_ id: String) {
    guard let count = open[id] else { return }
    open[id] = count > 1 ? count - 1 : nil
  }

  /// `idle`: no upload, build or recording owns the scan. Asked again right before the
  /// files go, since the server's answer takes a moment. `poster` makes the thumbnail
  /// while the video is still here.
  /// Returns how many scans left the phone.
  @discardableResult
  func run(root: URL, api: URL, idle: @escaping @MainActor (LocalCapture) -> Bool,
    poster: @escaping @MainActor (LocalCapture) async -> Void, confirm: Confirm) async -> Int {
    guard !running else { again = true; return 0 }
    running = true
    var freed = 0
    defer { running = false }
    repeat {
      again = false
      freed += await pass(root: root, api: api, idle: idle, poster: poster, confirm: confirm)
    } while again && !Task.isCancelled
    return freed
  }

  private func pass(root: URL, api: URL, idle: @MainActor (LocalCapture) -> Bool,
    poster: @MainActor (LocalCapture) async -> Void, confirm: Confirm) async -> Int {
    var freed = 0
    let read = await Task.detached(priority: .utility) { () -> [(LocalCapture, UUID)] in
      let rows = (try? LocalCapture.list(at: root)) ?? []
      for row in rows where row.freed {
        StoredScans.clear(row)
        StoredScans.clearViews(row)
      }
      return rows.compactMap { row in StoredScans.candidate(row, api: api).map { (row, $0) } }
    }.value
    var waiting = read[...]
    while !waiting.isEmpty, !Task.isCancelled {
      let batch = waiting.prefix(SceneHTTP.storedBatch)
      waiting = waiting.dropFirst(batch.count)
      // Offline, signed out or a server without the route: every file stays.
      guard let held = try? await confirm(batch.map(\.1)) else { return freed }
      for (capture, id) in batch {
        guard let bytes = held[id], !Task.isCancelled else { continue }
        await poster(capture)
        guard !Task.isCancelled, open[capture.id] == nil, idle(capture) else { continue }
        do {
          // Synchronous on purpose: nothing can claim the scan between the check and the mark.
          try CaptureInventory.markStored(capture, as: StoredScan(captureID: id, bytes: bytes))
        } catch {
          NSLog("Scan %@ kept: %@", capture.id, ModelDiagnostics.reason(error))
          continue
        }
        await Task.detached(priority: .utility) { StoredScans.clear(capture) }.value
        freed += 1
      }
    }
    return freed
  }
}
