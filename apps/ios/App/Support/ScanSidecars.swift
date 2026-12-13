import Foundation
import LiveSplat

struct ScanSidecars: Sendable {
  let directory: URL
  init(capture: URL) {
    directory = capture.deletingLastPathComponent().deletingLastPathComponent()
      .appendingPathComponent("ScanData").appendingPathComponent(capture.lastPathComponent)
  }
  var splatCache: URL { directory.appendingPathComponent("splat.lod") }
  var meshURL: URL { directory.appendingPathComponent("mesh.ply") }
  var logURL: URL { directory.appendingPathComponent("coverage.jsonl") }
  func save(_ mesh: ScanMesh, coverage: MeshCoverage) throws {
    guard !mesh.faces.isEmpty else { return }
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    try mesh.encoded().write(to: meshURL, options: .atomic)
    try coverage.write(to: logURL)
  }
  func remove() throws {
    if FileManager.default.fileExists(atPath: directory.path) {
      try FileManager.default.removeItem(at: directory)
    }
  }
}
