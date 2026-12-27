import Capture
import Foundation

struct AreaInventory: Codable, Sendable {
  struct Member: Codable, Sendable {
    let file: String
    let path: String
    let bytes: Int
    var image: Bool {
      path.hasPrefix("images/")
        && ["heic", "heif", "jpg", "jpeg"].contains(
          (path as NSString).pathExtension.lowercased())
    }
  }
  var version = 1
  let members: [Member]

  static func safe(_ path: String) -> Bool {
    let parts = path.split(separator: "/", omittingEmptySubsequences: false)
    return parts.count >= 2 && ["images", "checkpoints"].contains(String(parts[0]))
      && !path.contains("\\") && !path.contains("\0")
      && parts.allSatisfy { !$0.isEmpty && $0 != "." && $0 != ".." }
  }

  /// Keep the original directory tree intact until the flat inventory is durable.
  static func freeze(_ directory: URL) throws -> Self {
    let fm = FileManager.default
    let source = directory.appendingPathComponent("originals", isDirectory: true)
    var result: [Member] = []
    func visit(_ folder: URL, prefix: String) throws {
      for url in try fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        .sorted(by: { $0.lastPathComponent < $1.lastPathComponent })
      {
        let values = try url.resourceValues(forKeys: [
          .isRegularFileKey, .isSymbolicLinkKey,
          .isDirectoryKey, .fileSizeKey,
        ])
        let path = prefix + url.lastPathComponent
        guard values.isSymbolicLink != true else { throw CaptureError.invalidFile }
        if values.isDirectory == true {
          try visit(url, prefix: path + "/")
        } else {
          guard values.isRegularFile == true, Self.safe(path), let bytes = values.fileSize else {
            throw CaptureError.invalidFile
          }
          let name = String(format: "area_%08d.bin", result.count)
          try fm.linkItem(at: url, to: directory.appendingPathComponent(name))
          result.append(Member(file: name, path: path, bytes: bytes))
        }
      }
    }
    try visit(source, prefix: "")
    let inventory = Self(members: result)
    guard result.contains(where: \.image) else { throw CaptureError.incomplete }
    try JSONEncoder().encode(inventory).write(
      to: directory.appendingPathComponent("area.json"),
      options: .atomic)
    try fm.removeItem(at: source)
    return inventory
  }

  static func load(_ directory: URL) throws -> Self {
    let index = try JSONDecoder().decode(Self.self,
      from: ScanMetadata.read(directory.appendingPathComponent("area.json")))
    guard index.version == 1, index.members.contains(where: \.image) else { throw CaptureError.invalidFile }
    var paths = Set<String>()
    for (i, member) in index.members.enumerated() {
      guard member.file == String(format: "area_%08d.bin", i), safe(member.path),
        paths.insert(member.path).inserted else { throw CaptureError.invalidFile }
      let info = try directory.appendingPathComponent(member.file)
        .resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true,
        info.fileSize == member.bytes else { throw CaptureError.invalidFile }
    }
    // An interrupted export may have left only part of the working tree.
    // RealityKit owns the checkpoint contents, but the input images must still match.
    let area = ScanSidecars(capture: directory).directory.appendingPathComponent("area")
    if FileManager.default.fileExists(atPath: area.path) {
      for folder in [area, area.appendingPathComponent("images"), area.appendingPathComponent("checkpoints")] {
        let info = try folder.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard info.isDirectory == true, info.isSymbolicLink != true else { throw CaptureError.invalidFile }
      }
      for member in index.members where member.image {
        let info = try area.appendingPathComponent(member.path)
          .resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
        guard info.isRegularFile == true, info.isSymbolicLink != true,
          info.fileSize == member.bytes else { throw CaptureError.incomplete }
      }
    }
    return index
  }

  /// RealityKit can modify checkpoints. Always give it a private copy, never the archived inode.
  static func materialize(_ directory: URL) throws -> URL {
    let files = ScanSidecars(capture: directory)
    let target = files.directory.appendingPathComponent("area")
    let fm = FileManager.default
    let index = try load(directory)
    if fm.fileExists(atPath: target.path) { return target }
    let staging = files.directory.appendingPathComponent("area.pending")
    if fm.fileExists(atPath: staging.path) { try fm.removeItem(at: staging) }
    try fm.createDirectory(
      at: staging.appendingPathComponent("checkpoints"), withIntermediateDirectories: true)
    for member in index.members {
      let original = directory.appendingPathComponent(member.file)
      let output = staging.appendingPathComponent(member.path)
      try fm.createDirectory(
        at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
      if member.path.hasPrefix("images/") {
        try fm.linkItem(at: original, to: output)
      } else {
        try fm.copyItem(at: original, to: output)
      }
    }
    try fm.moveItem(at: staging, to: target)
    return target
  }
}
