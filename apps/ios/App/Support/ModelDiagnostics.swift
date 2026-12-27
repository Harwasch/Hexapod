import Capture
import Foundation
import Globe
import Upload

/// Capture statistics contain only categories and numbers. Cloud job failures
/// go to the separate local diagnostics log, outside the uploaded archive.
struct ModelDiagnostics: Codable, Sendable {
  enum Outcome: String, Codable, Sendable {
    case accepted, captureError, tracking, resolution, exposure, texture, blur, novelty, writer
  }
  private(set) var accepted = 0
  private(set) var rejected: [String: Int] = [:]
  private(set) var previousFailure: String?
  private static let key = "hex.lastScanFailure"

  mutating func record(_ outcome: Outcome) {
    if outcome == .accepted { accepted += 1 }
    else { rejected[outcome.rawValue, default: 0] += 1 }
  }

  static func recordJob(
    _ progress: CatalogCaptureState.ModelProgress?, previous: CatalogCaptureState.ModelProgress?,
    for capture: LocalCapture
  ) {
    guard let progress, let error = progress.failure,
      previous?.failure != error || previous?.finishedAt != progress.finishedAt else { return }
    UploadDiagnostics.modelFailure(error, in: capture.uploadDirectory, captureID: capture.id,
      credential: APICredentials.token)
  }

  static func reason(_ error: any Error) -> String {
    let reason: String
    if let stage = error as? ScanReadiness { reason = stage.rawValue }
    else if let capture = error as? CaptureError { reason = String(describing: capture) }
    else if let video = error as? VideoFailure { reason = video.rawValue }
    else {
      // Never serialize localized descriptions, file paths or arbitrary userInfo.
      func code(_ value: NSError) -> String {
        let domains = ["AVFoundationErrorDomain", "ARErrorDomain", NSOSStatusErrorDomain,
          NSCocoaErrorDomain, NSPOSIXErrorDomain]
        let name = domains.contains(value.domain) ? value.domain : "Error"
        return "\(name)(\(value.code))"
      }
      let value = error as NSError
      let underlying = value.userInfo[NSUnderlyingErrorKey] as? NSError
      reason = code(value) + (underlying.map { " " + code($0) } ?? "")
    }
    return reason
  }

  enum VideoFailure: String, Error {
    case addInput, startWriting, writerStatus, appendPixel, finishWriting
    case addOutput, startReading, sampleCount
  }

  static func failure(_ error: any Error, stage: String? = nil, directory: URL? = nil,
    defaults: UserDefaults = .standard)
  {
    let code = reason(error)
    let summary = (stage.map { $0 + " " } ?? "") + code
    NSLog("Scan failure %@", summary)
    defaults.set(summary, forKey: key)
    if let directory, let stage {
      SessionJournal.note(.error(stage: stage, code: code), in: directory)
    }
  }

  // A failed scan has no shareable manifest. Carry the failure into the next
  // saved scan, outside the bundle, before its uploader starts appending JSONL.
  func export(for directory: URL, defaults: UserDefaults = .standard) throws {
    var report = self
    report.previousFailure = defaults.string(forKey: Self.key)
    let folder = LocalCapture(directory: directory, upload: nil).uploadDirectory
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    var data = try JSONEncoder().encode(report)
    data.append(10)
    try data.write(to: UploadDiagnostics.file(in: folder), options: .withoutOverwriting)
    defaults.removeObject(forKey: Self.key)
  }
}
