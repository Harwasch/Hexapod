import Capture
import Foundation
import Upload

struct CaptureDetails: Codable, Sendable {
  var siteName: String?
  var siteID: UUID?
  var duration: TimeInterval

  static func read(_ data: Data) -> Self? {
    guard data.count <= 64 << 10, String(data: data, encoding: .utf8) != nil,
      let value = try? JSONDecoder().decode(Self.self, from: data), value.duration >= 0,
      value.siteName.map({ (1...200).contains($0.unicodeScalars.count) }) ?? true else { return nil }
    return value
  }
}

struct LocalCapture: Identifiable, Sendable {
  let directory: URL
  let upload: UploadState?
  private(set) var quarantined = false
  private(set) var savedJob: ModelJob?
  private(set) var summary: CaptureSummary?
  var manifest: CaptureManifest? {
    quarantined ? nil : try? ScanMetadata.manifest(directory)
  }
  var details: CaptureDetails? {
    guard !quarantined, let data = try? ScanMetadata.read(directory.appendingPathComponent("capture-info.json"), limit: 1 << 20)
    else { return nil }
    var details = summary?.recovered != nil ? CaptureDetails.read(data)
      : try? JSONDecoder().decode(CaptureDetails.self, from: data)
    if ScanSidecars(capture: directory).imported { details?.siteID = nil }
    return details
  }
  var frozenArea: Bool {
    FileManager.default.fileExists(atPath: directory.appendingPathComponent("area.json").path)
  }
  var isModel: Bool { frozenArea || FileManager.default.fileExists(atPath: directory.appendingPathComponent("stills.json").path) }
  var interrupted: Bool {
    quarantined || (!FileManager.default.fileExists(atPath: directory.appendingPathComponent("manifest.json").path)
      && FileManager.default.fileExists(atPath: directory.appendingPathComponent("frames.jsonl").path))
  }
  var canTrainSplat: Bool { hasVideo && !isModel && !interrupted }
  var hasVideo: Bool { FileManager.default.fileExists(atPath: directory.appendingPathComponent("rgb.mov").path) }
  var isSimulated: Bool {
    if let summary { return summary.simulated }
    struct Identity: Decodable { let device: String }
    guard let data = try? ScanMetadata.read(directory.appendingPathComponent("manifest.json")),
      let identity = try? JSONDecoder().decode(Identity.self, from: data) else { return false }
    return identity.device.hasPrefix("Simulated")
  }
  var cloudSplat: CloudSplatRecord? { quarantined ? nil : CloudSplatRecord.load(for: self) }
  var phoneSplat: PhoneSplatRecord? { quarantined ? nil : PhoneSplatRecord.load(for: self) }
  var uploadDirectory: URL {
    directory.deletingLastPathComponent().deletingLastPathComponent()
      .appendingPathComponent("Uploads/\(id)")
  }
  var id: String { directory.lastPathComponent }
  var status: String {
    if let upload {
      if upload.lastError != nil { return "Retry" }
      if upload.jobID != nil { return "Uploaded" }
      if upload.uploadComplete { return "Stored in cloud" }
      return "Uploading"
    }
    return "Local"
  }
  static func list(at root: URL) throws -> [LocalCapture] {
    try CaptureInventory.list(at: root)
  }

  static func recover(at root: URL) throws -> [LocalCapture] {
    let rows = try list(at: root)
    for row in rows where row.interrupted {
      // Video recovery owns its sidecars, including a half-restored mesh.
      if row.hasVideo && !row.isModel && (try? VideoRecovery(directory: row.directory).isModelSession()) != true { continue }
      guard FileManager.default.fileExists(atPath: row.directory.appendingPathComponent("session.jsonl").path) else { continue }
      do { try SessionJournal.recoverMesh(in: row.directory) }
      catch { NSLog("Mesh recovery %@: %@", row.id, ModelDiagnostics.reason(error)) }
    }
    return rows
  }
}
