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
    else { reason = "\(type(of: error)) (\((error as NSError).code))" }
    return reason
  }

  static func failure(_ error: any Error, defaults: UserDefaults = .standard) {
    let reason = reason(error)
    NSLog("Scan failure %@", reason)
    defaults.set(reason, forKey: key)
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
