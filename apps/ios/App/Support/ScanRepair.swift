import Capture
import Foundation

extension VideoRecovery {
  static var version: String { Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "development" }
  private var failure: URL { evidence.appendingPathComponent("failure.json") }

  func failed(version: String = Self.version) -> Bool {
    guard let data = try? ScanMetadata.read(failure, limit: 4096),
      let record = try? JSONDecoder().decode([String: String].self, from: data) else { return false }
    return record["version"] == version
  }

  func remember(_ error: Failure, version: String) throws {
    try FileManager.default.createDirectory(at: evidence, withIntermediateDirectories: true)
    try JSONEncoder().encode(["version": version, "reason": error.rawValue]).write(to: failure, options: .atomic)
    SessionJournal.note(.error(stage: "recovery", code: error.rawValue), in: directory)
  }

  /// The old multipart offsets and even its completion receipt describe different
  /// bytes. Keep the files for diagnosis, without changing the scan's live id.
  func retireArchive() throws {
    let uploads = LocalCapture(directory: directory, upload: nil).uploadDirectory
    guard let info = try Self.attributes(uploads) else { return }
    guard info[.type] as? FileAttributeType == .typeDirectory else { throw CaptureError.invalidFile }
    let fm = FileManager.default
    let stale = evidence.appendingPathComponent("archive-" + UUID().uuidString)
    for name in try fm.contentsOfDirectory(atPath: uploads.path)
    where ["upload.json", "archive.plist", "capture.hexcap", "capture.hexcap.partial",
      FullArchive.marker, UploadRetryBook.file].contains(name)
      || (name.hasPrefix("part") && name.hasSuffix(".body")) {
      try fm.createDirectory(at: stale, withIntermediateDirectories: true)
      try fm.moveItem(at: uploads.appendingPathComponent(name), to: stale.appendingPathComponent(name))
    }
  }
}

/// Stop and launch can overlap. Serialize the scans even across AVFoundation awaits.
/// Only the short restore moves share the inventory lock.
actor ScanRepair {
  static let shared = ScanRepair()
  private var busy = false
  private var waiting: [CheckedContinuation<Void, Never>] = []

  private func acquire() async {
    if busy { await withCheckedContinuation { waiting.append($0) } }
    else { busy = true }
  }

  private func release() {
    if waiting.isEmpty { busy = false }
    else { waiting.removeFirst().resume() }
  }

  enum Outcome { case saved, failed, deferred }

  func stopped(_ directory: URL, reader: any MovieSamples, version: String = VideoRecovery.version) async -> Outcome {
    await acquire()
    defer { release() }
    return await attempt(VideoRecovery(directory: directory), reader: reader, version: version)
  }

  private func attempt(_ scan: VideoRecovery, reader: any MovieSamples, version: String) async -> Outcome {
    do {
      if scan.failed(version: version) { return .failed }
      return try await scan.repair(using: reader) ? .saved : .failed
    } catch let failure as VideoRecovery.Failure {
      try? scan.remember(failure, version: version)
      return .failed
    } catch {
      // Protected data, out of space or an interrupted read: try on the next pass.
      NSLog("Scan repair deferred: %@", ModelDiagnostics.reason(error))
      return .deferred
    }
  }

  func restore(at root: URL, reader: any MovieSamples, version: String = VideoRecovery.version) async {
    let shelf = root.deletingLastPathComponent().appendingPathComponent("Quarantine/Captures")
    for parent in [root, shelf] {
      guard let directories = try? CaptureInventory.folders(parent) else { continue }
      for directory in directories {
        await acquire()
        defer { release() }
        let target = root.appendingPathComponent(directory.lastPathComponent)
        guard !RecordingDirectories.shared.contains(directory), !RecordingDirectories.shared.contains(target)
        else { continue }
        do {
          if parent == shelf, try VideoRecovery.attributes(target) != nil { continue }
          let scan = VideoRecovery(directory: directory)
          if try scan.candidate() {
            guard await attempt(scan, reader: reader, version: version) == .saved else { continue }
          } else {
            // A kill after committing in quarantine, before the final rename.
            guard parent == shelf, try VideoRecovery.attributes(scan.original) != nil,
              try ScanMetadata.manifest(directory).recovered != nil else { continue }
          }
          if parent == shelf { try CaptureInventory.restore(directory, to: target) }
        } catch { NSLog("Scan restore deferred: %@", ModelDiagnostics.reason(error)) }
      }
    }
  }
}
