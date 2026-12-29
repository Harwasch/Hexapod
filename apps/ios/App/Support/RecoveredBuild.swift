import Foundation
import Networking

/// The recovered manifest itself is the durable request, even if the app is killed
/// immediately after publishing it. Both the sheet and foreground resume join here.
actor RecoveredBuild {
  static let shared = RecoveredBuild()
  private var submissions: [String: Task<Bool, Never>] = [:]

  private static func receipt(_ directory: URL) -> URL {
    ScanSidecars(capture: directory).directory.appendingPathComponent("recovered-build.json")
  }

  static func confirmed(_ directory: URL, start: String) -> Bool {
    guard let data = try? ScanMetadata.read(receipt(directory), limit: 1024) else { return false }
    return (try? JSONDecoder().decode(String.self, from: data)) == start
  }

  func submit(_ directory: URL, configuration: ServiceConfiguration,
    transport: any APITransport = URLSessionAPITransport()) async -> Bool {
    let key = directory.path
    if let running = submissions[key] { return await running.value }
    guard let manifest = try? ScanMetadata.manifest(directory) else { return false }
    guard let recovered = manifest.recovered else {
      return await SceneHTTP.finishRoom(directory, configuration: configuration, build: true, transport: transport)
    }
    if Self.confirmed(directory, start: manifest.startedAt) { return true }
    guard let start = ISO8601DateFormatter().date(from: manifest.startedAt),
      !configuration.writeToken.isEmpty else { return false }
    // After a lost response, Stop returns the scan's existing choice. The server
    // also locks the scan and dispatches a deterministic job for the archive.
    let task = Task {
      let chosen = await SceneHTTP.finishRoom(directory, configuration: configuration, build: true,
        stoppedAt: start.addingTimeInterval(recovered.duration), transport: transport)
      guard chosen else { return false }
      do {
        let file = Self.receipt(directory)
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(manifest.startedAt).write(to: file, options: .atomic)
      } catch { NSLog("Build receipt deferred: %@", ModelDiagnostics.reason(error)) }
      return true
    }
    submissions[key] = task
    defer { submissions[key] = nil }
    return await task.value
  }
}
