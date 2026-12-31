import Foundation
import LiveSplat

extension ScanMesh {
  // The PLY reader accepts a 512-byte header, 2M vertices and 4M faces.
  static let maximumEncodedBytes = 512 + 2_000_000 * 12 + 4_000_000 * 14
}

protocol ScanLog {
  func write(to url: URL) throws
}
extension ScanCoverage: ScanLog {}
extension MeshCoverage: ScanLog {}

struct ScanSidecars: Sendable {
  let directory: URL
  init(capture: URL) {
    directory = capture.deletingLastPathComponent().deletingLastPathComponent()
      .appendingPathComponent("ScanData").appendingPathComponent(capture.lastPathComponent)
  }
  var guestLinks: URL { directory.appendingPathComponent("GuestLinks") }
  var imported: Bool { FileManager.default.fileExists(atPath: guestLinks.path) }
  var splatCache: URL { directory.appendingPathComponent("splat.lod") }
  var meshURL: URL { directory.appendingPathComponent("mesh.ply") }
  var logURL: URL { directory.appendingPathComponent("coverage.jsonl") }
  func save(_ mesh: ScanMesh, coverage: any ScanLog, original: URL? = nil) throws {
    guard !mesh.faces.isEmpty else { return }
    if let original { try mesh.encoded().write(to: original, options: .atomic) }
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    if let original {
      try FileManager.default.linkItem(at: original, to: meshURL)
    } else {
      try mesh.encoded().write(to: meshURL, options: .atomic)
    }
    try coverage.write(to: logURL)
  }
  func remove() throws {
    if FileManager.default.fileExists(atPath: directory.path) {
      try FileManager.default.removeItem(at: directory)
    }
  }
}
