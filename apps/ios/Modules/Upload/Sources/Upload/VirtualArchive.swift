import Capture
import Foundation

/// USTAR is concatenation: headers, exact member bytes, block padding and two end blocks.
/// Freeze the transported manifest (encoding it again may reorder keys) and the identities
/// of the immutable files included after the live diff. Never persist a sandbox path.
struct VirtualArchive: Sendable {
  private struct Stamp: Codable, Equatable, Sendable {
    let inode: UInt64
    let modified: Date

    init(_ url: URL, bytes: UInt64) throws {
      let info = try FileManager.default.attributesOfItem(atPath: url.path)
      guard info[.type] as? FileAttributeType == .typeRegular,
        (info[.size] as? NSNumber)?.uint64Value == bytes,
        let inode = info[.systemFileNumber] as? NSNumber,
        let modified = info[.modificationDate] as? Date else { throw UploadError.changedArchive }
      self.inode = inode.uint64Value
      self.modified = modified
    }
  }

  private struct Index: Codable {
    let manifest: Data
    let sources: [String: Stamp]
  }

  private struct Member: Sendable {
    let name: String
    let start: UInt64
    let size: UInt64
    let stamp: Stamp?
  }

  let manifest: CaptureManifest
  let totalBytes: UInt64
  private let bundle: URL
  private let metadata: Data
  private let members: [Member]

  init(bundle: URL, directory: URL, omitting: [String: String]? = nil) throws {
    self.bundle = bundle
    let url = directory.appendingPathComponent("archive.plist")
    let index: Index
    if let omitting {
      let (data, manifest) = try CaptureArchive.transportManifest(bundle: bundle, omitting: omitting)
      var sources: [String: Stamp] = [:]
      for file in manifest.files where omitting[file.path] == nil {
        guard CaptureBundleWriter.safeName(file.path) else { throw CaptureError.invalidFile }
        sources[file.path] = try Stamp(bundle.appendingPathComponent(file.path), bytes: file.bytes)
      }
      index = Index(manifest: data, sources: sources)
      self.manifest = manifest
    } else {
      let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true,
        let size = info.fileSize, size <= 128 << 20 else { throw UploadError.invalidState }
      index = try PropertyListDecoder().decode(Index.self, from: Data(contentsOf: url))
      manifest = try JSONDecoder().decode(CaptureManifest.self, from: index.manifest)
    }
    guard manifest.supported, index.manifest.count <= 64 << 20 else { throw CaptureError.invalidFile }
    metadata = index.manifest
    var entries: [Member] = []
    var offset: UInt64 = 0
    func append(_ name: String, _ size: UInt64, _ stamp: Stamp?) {
      entries.append(Member(name: name, start: offset, size: size, stamp: stamp))
      offset += 512 + size + UInt64(CaptureArchive.padding(size))
    }
    append("manifest.json", UInt64(metadata.count), nil)
    var seen: Set<String> = ["manifest.json"]
    for file in manifest.files {
      guard seen.insert(file.path).inserted, CaptureBundleWriter.safeName(file.path),
        file.bytes < 8_589_934_592 else { throw CaptureError.invalidFile }
      if let stamp = index.sources[file.path] { append(file.path, file.bytes, stamp) }
      else if file.sha256 == nil { throw CaptureError.invalidFile }
    }
    guard entries.count == index.sources.count + 1 else { throw UploadError.invalidState }
    members = entries
    totalBytes = offset + 1024
    if omitting != nil {
      try PropertyListEncoder().encode(index).write(to: url, options: .atomic)
    }
  }

  func materialize(_ chunk: UploadChunk, destination: URL) throws {
    guard chunk.offset <= totalBytes, chunk.bytes <= totalBytes - chunk.offset else {
      throw UploadError.invalidPlan
    }
    let range = chunk.offset..<(chunk.offset + chunk.bytes)
    try BundleUploader.writeBody(destination) { output in
      // Unwritten ranges (padding and the final blocks) read back as zero.
      try output.truncate(atOffset: chunk.bytes)
      func write(_ data: Data, at start: UInt64) throws {
        let overlap = range.clamped(to: start..<(start + UInt64(data.count)))
        guard !overlap.isEmpty else { return }
        try output.seek(toOffset: overlap.lowerBound - chunk.offset)
        try output.write(contentsOf: data[Int(overlap.lowerBound - start)..<Int(overlap.upperBound - start)])
      }
      for entry in members {
        if entry.start >= range.upperBound { break }
        let start = entry.start + 512
        if start + entry.size <= range.lowerBound { continue }
        if start > range.lowerBound {
          try write(CaptureArchive.header(name: entry.name, size: entry.size), at: entry.start)
        }
        guard let stamp = entry.stamp else { try write(metadata, at: start); continue }
        let overlap = range.clamped(to: start..<(start + entry.size))
        guard !overlap.isEmpty else { continue }
        let source = bundle.appendingPathComponent(entry.name)
        guard try Stamp(source, bytes: entry.size) == stamp else { throw UploadError.changedArchive }
        try output.seek(toOffset: overlap.lowerBound - chunk.offset)
        try BundleUploader.copy(source, offset: overlap.lowerBound - start,
          bytes: overlap.upperBound - overlap.lowerBound, to: output)
        guard try Stamp(source, bytes: entry.size) == stamp else { throw UploadError.changedArchive }
      }
    }
  }
}
