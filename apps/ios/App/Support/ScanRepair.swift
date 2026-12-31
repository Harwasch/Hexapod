import Capture
import Foundation

extension VideoRecovery {
  static var version: String { Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "development" }
  private var failure: URL { evidence.appendingPathComponent("failure.json") }

  private struct Record: Codable {
    let version: String
    let reason: String
    // Earlier builds wrote only permanent failures.
    let attempts: Int?
    var failed: Bool { attempts.map { $0 >= 3 } ?? true }
  }

  private func record(version: String) throws -> Record? {
    guard try Self.attributes(failure) != nil else { return nil }
    let data = try ScanMetadata.read(failure, limit: 4096)
    guard let record = try? JSONDecoder().decode(Record.self, from: data),
      record.version == version else { return nil }
    return record
  }

  func failed(version: String = Self.version) -> Bool {
    (try? record(version: version)?.failed) == true
  }

  func remember(_ reason: String, version: String, permanent: Bool) throws -> Bool {
    let attempts = permanent ? nil : (try record(version: version)?.attempts ?? 0) + 1
    let record = Record(version: version, reason: reason, attempts: attempts)
    try FileManager.default.createDirectory(at: evidence, withIntermediateDirectories: true)
    try JSONEncoder().encode(record).write(to: failure, options: .atomic)
    guard record.failed else { return false }
    SessionJournal.note(.error(stage: "recovery", code: reason), in: directory)
    return true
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
      "refine-intent.json", FullArchive.marker, UploadRetryBook.file].contains(name)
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
    } catch {
      let failure = error as? VideoRecovery.Failure
      let reason = failure?.rawValue ?? ModelDiagnostics.reason(error)
      let permanent = failure == .missingFrameZero || failure == .invalidLog || failure == .oversizedMovie
      if !Task.isCancelled, !Self.unavailable(error),
        (try? scan.remember(reason, version: version, permanent: permanent)) == true {
        return .failed
      }
      NSLog("Scan repair deferred: %@", reason)
      return .deferred
    }
  }

  // AVFoundation can wrap a filesystem error several layers down.
  private static func unavailable(_ error: any Error) -> Bool {
    if error is CancellationError { return true }
    var cause: NSError? = error as NSError
    while let current = cause {
      switch current.domain {
      case NSCocoaErrorDomain:
        switch CocoaError.Code(rawValue: current.code) {
        case .fileNoSuchFile, .fileReadNoSuchFile, .fileReadUnknown, .fileReadNoPermission,
          .fileWriteNoPermission, .fileWriteVolumeReadOnly, .fileWriteOutOfSpace, .fileWriteUnknown,
          .userCancelled: return true
        default: break
        }
      case NSPOSIXErrorDomain where [EACCES, EPERM, ENOENT, EIO, ENOSPC, EDQUOT, EROFS, ECANCELED,
        EMFILE, ENFILE, EBUSY, EINTR].contains(Int32(clamping: current.code)): return true
      case NSURLErrorDomain where [NSURLErrorNoPermissionsToReadFile, NSURLErrorCannotOpenFile,
        NSURLErrorFileDoesNotExist, NSURLErrorCancelled].contains(current.code): return true
      default: break
      }
      cause = current.userInfo[NSUnderlyingErrorKey] as? NSError
    }
    return false
  }

  @discardableResult
  func restore(at root: URL, reader: any MovieSamples, version: String = VideoRecovery.version) async -> [LocalCapture] {
    var restored: [LocalCapture] = []
    let shelf = root.deletingLastPathComponent().appendingPathComponent("Quarantine/Captures")
    for parent in [root, shelf] {
      guard let directories = try? CaptureInventory.folders(parent) else { continue }
      for directory in directories {
        await acquire()
        defer { release() }
        let target = root.appendingPathComponent(directory.lastPathComponent)
        if Task.isCancelled { return restored }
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
          if parent == shelf, try !CaptureInventory.restore(directory, to: target) { continue }
          if let row = try CaptureInventory.repaired(at: target) { restored.append(row) }
        } catch { NSLog("Scan restore deferred: %@", ModelDiagnostics.reason(error)) }
      }
    }
    return restored
  }
}
