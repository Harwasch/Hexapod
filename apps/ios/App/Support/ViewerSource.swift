import Foundation
import Globe

/// Only the server's capture ID addresses a published model or splat.
struct ViewerSource: Sendable {
  enum Format: String { case model = "model.glb", splat = "splat.ply" }
  private struct CachedModel: Codable { let id: UUID; let revision: String? }
  let catalog: URL
  let format: Format
  let revision: String?
  var download: URL { catalog.appendingPathComponent(format.rawValue) }

  init?(capture: LocalCapture, api: URL?, remote: CatalogCaptureState?, fixture: Bool) {
    guard !fixture, let api else { return nil }
    let uploaded = capture.upload?.captureID.flatMap(UUID.init(uuidString:))
    let id: UUID
    var version = remote?.resultVersion
    if capture.isModel {
      guard let uploaded else { return nil }
      if let remote {
        guard remote.modelProgress?.ready == true else { return nil }
      } else {
        let files = ScanSidecars(capture: capture.directory)
        guard let data = try? Data(contentsOf: files.directory.appendingPathComponent("cloud-model.json")),
          let record = try? JSONDecoder().decode(CachedModel.self, from: data), record.id == uploaded
        else { return nil }
        version = record.revision
      }
      format = .model
      id = uploaded
    } else {
      guard remote?.hasSplat != false else { return nil }
      guard let scan = (remote?.status == "complete" ? uploaded : nil) ?? capture.cloudSplat?.scanID
      else { return nil }
      format = .splat
      id = scan
    }
    revision = version
    catalog = api.appendingPathComponent("captures/\(id.uuidString)")
    if format == .model, remote == nil,
      !FileManager.default.fileExists(atPath: cached(in: ScanSidecars(capture: capture.directory)).path) {
      return nil
    }
  }

  // Only a GLB successfully decoded from a published catalog asset can be reopened offline.
  func rememberModel(in files: ScanSidecars) throws {
    guard format == .model, let id = UUID(uuidString: catalog.lastPathComponent) else { return }
    try JSONEncoder().encode(CachedModel(id: id, revision: revision)).write(
      to: files.directory.appendingPathComponent("cloud-model.json"), options: .atomic)
  }
}

extension ViewerSource {
  func cached(in files: ScanSidecars) -> URL {
    let key = Data((revision ?? "published").utf8).prefix(48).map { String(format: "%02x", $0) }.joined()
    return files.directory.appendingPathComponent("\(catalog.lastPathComponent)-\(key)-\(format.rawValue)")
  }

  #if os(iOS)
    func asset(in files: ScanSidecars, refresh: Bool) async throws -> URL {
      let url = cached(in: files)
      let fm = FileManager.default
      if !refresh && fm.fileExists(atPath: url.path) { return url }
      let (file, response) = try await URLSession.shared.download(
        for: PhoneReads.request(download), delegate: PhoneReads.Redirects())
      defer { try? fm.removeItem(at: file) }
      guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
      try Task.checkCancellation()
      try fm.createDirectory(at: files.directory, withIntermediateDirectories: true)
      if fm.fileExists(atPath: url.path) { _ = try fm.replaceItemAt(url, withItemAt: file) }
      else { try fm.moveItem(at: file, to: url) }
      return url
    }
  #endif
}
