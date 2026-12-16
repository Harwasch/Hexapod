import Foundation
import Upload

struct CaptureDetails: Codable, Sendable {
  var siteName: String?
  var siteID: UUID?
  var duration: TimeInterval
}

struct LocalCapture: Identifiable, Sendable {
  let directory: URL
  let upload: UploadState?
  var details: CaptureDetails? {
    guard let data = try? Data(contentsOf: directory.appendingPathComponent("capture-info.json"))
    else { return nil }
    return try? JSONDecoder().decode(CaptureDetails.self, from: data)
  }
  var frozenArea: Bool {
    FileManager.default.fileExists(atPath: directory.appendingPathComponent("area.json").path)
  }
  var isModel: Bool { frozenArea || FileManager.default.fileExists(atPath: directory.appendingPathComponent("stills.json").path) }
  var interrupted: Bool {
    !FileManager.default.fileExists(atPath: directory.appendingPathComponent("manifest.json").path)
      && FileManager.default.fileExists(atPath: directory.appendingPathComponent("frames.jsonl").path)
  }
  var canTrainSplat: Bool { hasVideo && !isModel && !interrupted }
  var hasVideo: Bool { FileManager.default.fileExists(atPath: directory.appendingPathComponent("rgb.mov").path) }
  var isSimulated: Bool {
    struct Identity: Decodable { let device: String }
    guard let data = try? Data(contentsOf: directory.appendingPathComponent("manifest.json")),
      let identity = try? JSONDecoder().decode(Identity.self, from: data) else { return false }
    return identity.device.hasPrefix("Simulated")
  }
  var cloudSplat: CloudSplatRecord? { CloudSplatRecord.load(for: self) }
  var phoneSplat: PhoneSplatRecord? { PhoneSplatRecord.load(for: self) }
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
    guard FileManager.default.fileExists(atPath: root.path) else { return [] }
    return try FileManager.default.contentsOfDirectory(
      at: root, includingPropertiesForKeys: nil
    ).filter {
      if FileManager.default.fileExists(atPath: $0.appendingPathComponent("manifest.json").path) { return true }
      guard !RecordingDirectories.shared.contains($0),
        FileManager.default.fileExists(atPath: $0.appendingPathComponent("frames.jsonl").path)
      else { return false }
      return true
    }.map {
      LocalCapture(
        directory: $0,
        upload: try? UploadState.load(
          from:
            root.deletingLastPathComponent().appendingPathComponent(
              "Uploads/\($0.lastPathComponent)/upload.json")))
    }.sorted { $0.id < $1.id }
  }
}
