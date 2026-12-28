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

  private static func folders(_ parent: URL) throws -> [URL] {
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
          identifier == "hex.bundle." + state.bundleID.uuidString.lowercased(),
          !state.uploadComplete, let row = try? inspect(capture), !row.interrupted
        else { continue }
        return row
      }
      return nil
    }
  }

  static func list(at root: URL, forPlaces: Bool = false) throws -> [LocalCapture] {
    try lock.withLock {
      let quarantine = root.deletingLastPathComponent().appendingPathComponent("Quarantine/Captures")
      var rows: [LocalCapture] = []
      do {
        rows = try folders(quarantine).map { LocalCapture(directory: $0, upload: nil, quarantined: true) }
      } catch { NSLog("Scan quarantine unavailable: %@", ModelDiagnostics.reason(error)) }
      var sessions = Set<UUID>()
      for directory in try folders(root) where !RecordingDirectories.shared.contains(directory) {
        let capture = LocalCapture(directory: directory, upload: nil)
        do {
          guard let row = try inspect(capture) else {
            if forPlaces { rows.append(LocalCapture(directory: directory, upload: nil, quarantined: true)) }
            continue
          }
          if let upload = row.upload, !upload.uploadComplete, !sessions.insert(upload.bundleID).inserted {
            throw UploadError.invalidState
          }
          rows.append(row)
        } catch {
          guard !RecordingDirectories.shared.contains(directory) else { continue }
          rows.append(isolate(capture, in: quarantine, error: error))
        }
      }
      if forPlaces {
        // These are read-only evidence. Never feed them to recovery, upload or training.
        let base = root.deletingLastPathComponent()
        let discarded = base.appendingPathComponent("DiscardedScans")
        for folder in (try? folders(discarded)) ?? [] {
          rows.append(LocalCapture(directory: folder, upload: nil, quarantined: true))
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
      }
      return rows.sorted { $0.id < $1.id }
    }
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
    if names.contains("session.jsonl"), !capture.freed,
      manifest?.files.contains(where: { $0.path == "session.jsonl" }) == true
        || !SessionJournal.replayOmitted(in: directory) {
      try SessionJournal.read(in: directory) { _ in }
    }
    let job = try ModelJob.load(for: capture, manifest: manifest)
    let file = capture.uploadDirectory.appendingPathComponent("upload.json")
    let upload = fm.fileExists(atPath: file.path) ? try UploadState.load(from: file) : nil
    return LocalCapture(directory: directory, upload: upload, savedJob: job,
      summary: manifest.map(CaptureSummary.init))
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
      _ = try ScanMetadata.manifest(capture.directory)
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
