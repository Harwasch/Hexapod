import Capture
import Foundation
import Upload

/// Check size and type before allocating, including for uncommitted recordings.
enum ScanMetadata {
  static func read(_ url: URL, limit: Int = 64 << 20) throws -> Data {
    let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
    guard info.isRegularFile == true, info.isSymbolicLink != true,
      let size = info.fileSize, size > 0, size <= limit else { throw CaptureError.invalidFile }
    return try Data(contentsOf: url)
  }

  static func manifest(_ directory: URL) throws -> CaptureManifest {
    let manifest = try JSONDecoder().decode(CaptureManifest.self,
      from: read(directory.appendingPathComponent("manifest.json")))
    guard manifest.supported, manifest.frameLog == "frames.jsonl", manifest.frameCount > 0,
      (0...manifest.frameCount).contains(manifest.depthFrameCount),
      (0...manifest.frameCount).contains(manifest.smoothedDepthFrameCount),
      manifest.engine == nil || manifest.engine == "triangles" || manifest.engine == "area"
    else { throw CaptureError.invalidFile }
    return manifest
  }
}

/// All readers (including the background delegate) see the same classification.
/// Serialize enumeration and renames, never hold a lock across a suspension.
enum CaptureInventory {
  private static let lock = NSLock()
  private static let check = NSLock()

  static func folders(_ parent: URL) throws -> [URL] {
    let fm = FileManager.default
    guard fm.fileExists(atPath: parent.path) else { return [] }
    let keys: Set<URLResourceKey> = [.isDirectoryKey, .isSymbolicLinkKey]
    return try fm.contentsOfDirectory(at: parent, includingPropertiesForKeys: Array(keys))
      .filter {
        let info = try? $0.resourceValues(forKeys: keys)
        return info?.isDirectory == true && info?.isSymbolicLink != true
      }.sorted { $0.lastPathComponent < $1.lastPathComponent }
  }

  /// A background launch has a short deadline. Inspect transfer records first,
  /// without replaying unrelated journals or instantiating any camera services.
  static func backgroundCapture(at root: URL, identifier: String) throws -> LocalCapture? {
    guard identifier.hasPrefix("hex.bundle.") else { return nil }
    return try lock.withLock {
      for directory in try folders(root) where !RecordingDirectories.shared.contains(directory) {
        let capture = LocalCapture(directory: directory, upload: nil)
        let file = capture.uploadDirectory.appendingPathComponent("upload.json")
        guard let state = try? UploadState.load(from: file),
          identifier == state.sessionIdentifier,
          !state.uploadComplete, let row = try? inspect(capture), !row.interrupted,
          row.upload?.sessionIdentifier == identifier
        else { continue }
        return row
      }
      return nil
    }
  }

  /// `forPlaces` reads what the list shows and nothing more; see `glance`.
  static func list(at root: URL, forPlaces: Bool = false) throws -> [LocalCapture] {
    if forPlaces { return try glance(at: root) }
    // Two full checks side by side would read every recording twice.
    return try check.withLock { try checked(at: root) }
  }

  /// Every file of every scan is checked here, which takes long on a full phone. The
  /// inventory is held for one scan at a time, and never while its journal is read.
  private static func checked(at root: URL) throws -> [LocalCapture] {
    let quarantine = root.deletingLastPathComponent().appendingPathComponent("Quarantine/Captures")
    var rows: [LocalCapture] = []
    do {
      rows = try lock.withLock { try folders(quarantine) }
        .map { LocalCapture(directory: $0, upload: nil, quarantined: true) }
    } catch { NSLog("Scan quarantine unavailable: %@", ModelDiagnostics.reason(error)) }
    var sessions = Set<UUID>()
    var journals = JournalChecks.load(at: root)
    for directory in try lock.withLock({ try folders(root) }) {
      let capture = LocalCapture(directory: directory, upload: nil)
      func present() -> Bool {
        !RecordingDirectories.shared.contains(directory) && FileManager.default.fileExists(atPath: directory.path)
      }
      do {
        guard let row = try lock.withLock({ present() ? try inspect(capture) : nil }) else { continue }
        if !row.quarantined { try journals.check(row) }
        if let upload = row.upload, !upload.uploadComplete, !sessions.insert(upload.bundleID).inserted {
          throw UploadError.invalidState
        }
        rows.append(row)
      } catch {
        // Recorded, deleted or cleared of its files since the look above.
        guard let row = lock.withLock({
          present() && !capture.freed ? isolate(capture, in: quarantine, error: error) : nil
        }) else { continue }
        rows.append(row)
      }
    }
    journals.save(at: root, keeping: Set(rows.map(\.id)))
    return rows.sorted { $0.id < $1.id }
  }

  /// The rows Places draws, from each scan's small records. It waits for no check, moves
  /// nothing and reads no recording, so a phone full of scans still opens at once. A scan
  /// it cannot read shows as damaged; only the full check may set one aside.
  private static func glance(at root: URL) throws -> [LocalCapture] {
    let base = root.deletingLastPathComponent()
    let captures = try folders(root).filter { !RecordingDirectories.shared.contains($0) }
    var rows = captures.map(glimpse)
    // Only the repair pass may restore a quarantined recording.
    for shelf in ["Quarantine/Captures", "DiscardedScans"] {
      for folder in (try? folders(base.appendingPathComponent(shelf))) ?? [] {
        rows.append(LocalCapture(directory: folder, upload: nil, quarantined: true))
      }
    }
    var known = Set(rows.map(\.id))
    for name in ["Uploads", "ScanData"] {
      for folder in (try? folders(base.appendingPathComponent(name))) ?? [] {
        let id = folder.lastPathComponent
        let original = root.appendingPathComponent(id)
        guard !known.contains(id), !RecordingDirectories.shared.contains(original),
          !FileManager.default.fileExists(atPath: original.path),
          let files = try? FileManager.default.contentsOfDirectory(atPath: folder.path),
          !Set(files).isDisjoint(with: ["upload.json", "capture.hexcap", "mesh.ply", "place.json", "model.usdz"])
        else { continue }
        known.insert(id)
        rows.append(LocalCapture(directory: folder, upload: nil, quarantined: true))
      }
    }
    return rows.sorted { $0.id < $1.id }
  }

  private static func glimpse(_ directory: URL) -> LocalCapture {
    let capture = LocalCapture(directory: directory, upload: nil)
    do {
      let manifest: CaptureManifest?
      if FileManager.default.fileExists(atPath: directory.appendingPathComponent("manifest.json").path) {
        manifest = try ScanMetadata.manifest(directory)
      } else {
        guard capture.frozenArea, capture.interrupted else { throw CaptureError.incomplete }
        manifest = nil
      }
      return try row(capture, manifest: manifest)
    } catch {
      return LocalCapture(directory: directory, upload: nil, quarantined: true)
    }
  }

  private static func row(_ capture: LocalCapture, manifest: CaptureManifest?) throws -> LocalCapture {
    let job = try ModelJob.load(for: capture, manifest: manifest)
    let file = capture.uploadDirectory.appendingPathComponent("upload.json")
    let upload = FileManager.default.fileExists(atPath: file.path) ? try UploadState.load(from: file) : nil
    return LocalCapture(directory: capture.directory, upload: upload, savedJob: job,
      summary: manifest.map(CaptureSummary.init))
  }

  private static func inspect(_ capture: LocalCapture) throws -> LocalCapture? {
    let fm = FileManager.default
    let directory = capture.directory
    let names = try fm.contentsOfDirectory(atPath: directory.path)
    guard !names.isEmpty else { return nil }
    let manifest: CaptureManifest?
    if names.contains("manifest.json") {
      manifest = capture.freed ? try ScanMetadata.manifest(directory) : try validate(directory)
    } else {
      // The sweep and the background delegate may arrive before or during repair.
      if names.contains("frames.jsonl"), names.contains("rgb.mov"), !capture.isModel,
        !names.contains("shutters.bin"), !(try VideoRecovery(directory: directory).isModelSession()) {
        return LocalCapture(directory: directory, upload: nil, quarantined: true)
      }
      // Only a frozen area can be a legitimate local-only job.
      guard capture.frozenArea, names.contains("frames.jsonl") else { throw CaptureError.incomplete }
      manifest = nil
    }
    if let manifest, !capture.freed {
      guard (manifest.mode == "model") == capture.isModel,
        (manifest.video != nil) == capture.hasVideo,
        (manifest.engine == "area") == capture.frozenArea else { throw CaptureError.invalidFile }
    }
    if capture.frozenArea, !capture.freed { _ = try AreaInventory.load(directory) }
    return try row(capture, manifest: manifest)
  }

  /// Quarantine moved the bundle first. Return it last: a companion already
  /// home is valid on either interrupted path, two copies are a conflict.
  static func restore(_ directory: URL, to target: URL) throws {
    try lock.withLock {
      let fm = FileManager.default
      guard !RecordingDirectories.shared.contains(directory), !RecordingDirectories.shared.contains(target),
        try VideoRecovery.attributes(target) == nil else { return }
      let from = LocalCapture(directory: directory, upload: nil)
      let to = LocalCapture(directory: target, upload: nil)
      let pairs = [(ScanSidecars(capture: directory).directory, ScanSidecars(capture: target).directory),
        (from.uploadDirectory, to.uploadDirectory)]
      for (source, destination) in pairs {
        let old = try VideoRecovery.attributes(source), current = try VideoRecovery.attributes(destination)
        guard old == nil || current == nil else { throw CaptureError.invalidFile }
        if let info = old ?? current, info[.type] as? FileAttributeType != .typeDirectory {
          throw CaptureError.invalidFile
        }
      }
      for (source, destination) in pairs where try VideoRecovery.attributes(source) != nil {
        try fm.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        try fm.moveItem(at: source, to: destination)
      }
      try VideoRecovery(directory: target).retireArchive()
      try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
      try fm.moveItem(at: directory, to: target)
    }
  }

  private static func isolate(_ capture: LocalCapture, in quarantine: URL, error: any Error) -> LocalCapture {
    let fm = FileManager.default
    var location = capture.directory
    // File protection and other transient I/O errors leave the scan in place for retry.
    if error is DecodingError || error is CaptureError || error is UploadError
      || (error as? CocoaError)?.code == .fileReadNoSuchFile {
      do {
        try fm.createDirectory(at: quarantine, withIntermediateDirectories: true)
        var target = quarantine.appendingPathComponent(capture.id)
        if fm.fileExists(atPath: target.path) {
          target = quarantine.appendingPathComponent(UUID().uuidString)
        }
        // Move raw evidence first. Even a crash between renames leaves a red row.
        try fm.moveItem(at: capture.directory, to: target)
        location = target
        let isolated = LocalCapture(directory: target, upload: nil, quarantined: true)
        let companions = [
          (ScanSidecars(capture: capture.directory).directory, ScanSidecars(capture: target).directory),
          (capture.uploadDirectory, isolated.uploadDirectory),
        ]
        for (source, destination) in companions where fm.fileExists(atPath: source.path) {
          try fm.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
          try fm.moveItem(at: source, to: destination)
        }
      } catch { NSLog("Scan quarantine move failed: %@", ModelDiagnostics.reason(error)) }
    }
    NSLog("Scan %@ isolated: %@", capture.id, ModelDiagnostics.reason(error))
    return LocalCapture(directory: location, upload: nil, quarantined: true)
  }

  /// The one step that lets a scan's raw files go. The archive the server measured must
  /// be the finished upload on disk now, not the one the pass started with.
  static func markStored(_ capture: LocalCapture, as stored: StoredScan) throws {
    try lock.withLock {
      let upload = try UploadState.load(from: capture.uploadDirectory.appendingPathComponent("upload.json"))
      guard upload.uploadComplete, upload.archiveIncomplete != true, upload.totalBytes == stored.bytes,
        upload.captureID.flatMap(UUID.init(uuidString:)) == stored.captureID,
        !CloudRefineIntent.pending(for: capture), !RecordingDirectories.shared.contains(capture.directory)
      else { throw UploadError.changedArchive }
      let manifest = try ScanMetadata.manifest(capture.directory)
      guard manifest.recovered == nil || RecoveredBuild.confirmed(capture.directory, start: manifest.startedAt)
      else { throw UploadError.changedArchive }
      try JSONEncoder().encode(stored).write(
        to: capture.directory.appendingPathComponent(StoredScan.file), options: .atomic)
    }
  }

  // Serialize the upload.json rename with inspect(), which would otherwise
  // quarantine a healthy scan if the file vanished between stat and load.
  static func requireFullArchive(for capture: LocalCapture) throws {
    try lock.withLock {
      _ = try validate(capture.directory)
      try FullArchive.require(in: capture.uploadDirectory)
    }
  }

  private static func validate(_ directory: URL) throws -> CaptureManifest {
    let manifest = try ScanMetadata.manifest(directory)
    var names: Set<String> = ["manifest.json"]
    // Builds 41–44 listed the growing lifecycle tail; its Stop-time size is stale by design.
    for file in manifest.files where !CaptureManifest.mutableMembers.contains(file.path) {
      guard CaptureBundleWriter.safeName(file.path), names.insert(file.path).inserted,
        file.bytes < 8_589_934_592 else { throw CaptureError.invalidFile }
      let url = directory.appendingPathComponent(file.path)
      let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true,
        info.fileSize == Int(file.bytes) else { throw CaptureError.incomplete }
      if file.path == manifest.frameLog || file.path == manifest.video || file.path.hasSuffix(".jpg") {
        guard file.bytes > 0 else { throw CaptureError.incomplete }
      }
    }
    guard names.contains(manifest.frameLog), names.contains("rgb.mov") == (manifest.video != nil),
      names.contains("stills.json") == (manifest.mode == "model"),
      names.contains("area.json") == (manifest.engine == "area")
    else { throw CaptureError.incomplete }
    if manifest.mode == "model" {
      let stills = try ModelSamples.readStills(directory)
      guard stills.allSatisfy({ names.contains($0.file) }) else { throw CaptureError.incomplete }
    }
    return manifest
  }
}

/// A finished journal never changes, so one full read proves it for good. Kept on disk:
/// decoding every scan's journal again at each launch held up the uploads behind it.
struct JournalChecks {
  struct Stamp: Codable, Equatable {
    let bytes: Int
    let changed: Date
  }
  private static let file = "JournalChecks.json"
  private(set) var proved: [String: Stamp] = [:]
  private var changed = false

  static func load(at root: URL) -> Self {
    let url = root.deletingLastPathComponent().appendingPathComponent(file)
    var checks = Self()
    if let data = try? ScanMetadata.read(url, limit: 4 << 20),
      let proved = try? JSONDecoder().decode([String: Stamp].self, from: data) { checks.proved = proved }
    return checks
  }

  mutating func check(_ capture: LocalCapture) throws {
    let directory = capture.directory
    let journal = directory.appendingPathComponent("session.jsonl")
    guard !capture.freed, FileManager.default.fileExists(atPath: journal.path) else { return }
    let info = try FileManager.default.attributesOfItem(atPath: journal.path)
    let stamp = (info[.size] as? NSNumber).flatMap { size in
      (info[.modificationDate] as? Date).map { Stamp(bytes: size.intValue, changed: $0) }
    }
    if let stamp, proved[capture.id] == stamp { return }
    let manifest = capture.manifest
    if manifest?.files.contains(where: { $0.path == "session.jsonl" }) != true,
      manifest?.recovered != nil || SessionJournal.replayOmitted(in: directory) { return }
    try SessionJournal.read(in: directory) { _ in }
    // An area scan without a manifest may still be written to.
    guard let stamp, capture.manifest != nil else { return }
    proved[capture.id] = stamp
    changed = true
  }

  func save(at root: URL, keeping ids: Set<String>) {
    let kept = proved.filter { ids.contains($0.key) }
    guard changed || kept.count != proved.count, let data = try? JSONEncoder().encode(kept) else { return }
    try? data.write(to: root.deletingLastPathComponent().appendingPathComponent(Self.file), options: .atomic)
  }
}
