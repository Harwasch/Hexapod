import Capture
import Foundation
import Networking
#if canImport(CryptoKit)
  import CryptoKit
#else
  import Perception
#endif
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Only immutable segment candidates can be omitted. Preview chunks never
/// replace mesh.ply. Old servers without member hashes get the full archive.
enum UploadDiff {
  private struct Member: Codable, Hashable, Sendable {
    let path: String
    let bytes: UInt64
    let sha256: String?
  }
  private struct Body: Encodable {
    let scanId: UUID
    let files: [Member]
  }
  private struct Reply: Decodable {
    let have: [Member]
    let videoPieces: Bool?
  }

  private static func digest(_ file: BundleFile, in bundle: URL) throws -> String? {
    guard LiveSegments.eligible(file.path), file.bytes <= 8 << 20 else { return nil }
    let url = bundle.appendingPathComponent(file.path)
    let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
    guard info.isRegularFile == true, info.isSymbolicLink != true, info.fileSize == Int(file.bytes)
    else { throw CaptureError.invalidFile }
    let data = try Data(contentsOf: url, options: .mappedIfSafe)
    guard data.count == Int(file.bytes) else { throw CaptureError.invalidFile }
    return digest(data)
  }

  static func digest(_ data: Data) -> String {
    #if canImport(CryptoKit)
      return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    #else
      return SHA256Digest.hex(data)
    #endif
  }

  struct Plan: Sendable {
    var omitting: [String: String] = [:]
    var movieSHA256: String?
  }

  /// Hash the whole movie and the individual ranges in one sequential pass.
  private static func movie(_ file: BundleFile, in bundle: URL) throws -> ([Member], String) {
    let url = bundle.appendingPathComponent(file.path)
    let info = try FileManager.default.attributesOfItem(atPath: url.path)
    guard file.bytes > 0, file.bytes < 8_589_934_592, info[.type] as? FileAttributeType == .typeRegular,
      (info[.size] as? NSNumber)?.uint64Value == file.bytes else { throw CaptureError.invalidFile }
    let input = try FileHandle(forReadingFrom: url)
    defer { try? input.close() }
    var files: [Member] = []
    #if canImport(CryptoKit)
      var hash = SHA256()
    #else
      var hash = SHA256Digest()
    #endif
    func hashPiece(_ index: UInt64) throws {
      let piece = MoviePiece(index: index, length: file.bytes)
      let data = try piece.read(from: input)
      hash.update(data: data)
      files.append(Member(path: piece.name, bytes: piece.bytes, sha256: digest(data)))
    }
    for index in 0...((file.bytes - 1) / MoviePiece.size) {
      try Task.checkCancellation()
      #if canImport(ObjectiveC)
        // Foundation's NSData backing must not survive the whole synchronous pass.
        try autoreleasepool { try hashPiece(index) }
      #else
        try hashPiece(index)
      #endif
    }
    #if canImport(CryptoKit)
      return (files, hash.finalize().map { String(format: "%02x", $0) }.joined())
    #else
      return (files, hash.finalize())
    #endif
  }

  /// Recheck storage for every new preparation. Once upload.json exists its
  /// multipart state owns a fixed archive, so the queue never calls us on resume.
  static func plan(bundle: URL, api: URL, bundleID: UUID, token: String,
    transport: any APITransport = URLSessionAPITransport(), phone: PhoneInstance = .shared) async -> Plan {
    guard !token.isEmpty else { return Plan() }
    do {
      let manifest = try CaptureArchive.transportManifest(bundle: bundle).manifest
      let files = try manifest.files.map {
        Member(path: $0.path, bytes: $0.bytes, sha256: try digest($0, in: bundle))
      }
      let url = api.appendingPathComponent("captures/bundles/" + bundleID.uuidString.lowercased() + "/diff")
      var post = SceneHTTP.request(url, token: token)
      post.timeoutInterval = 15
      post.setValue(PhoneHistory.instance(for: api, using: phone), forHTTPHeaderField: PhoneHistory.header)
      func ask(_ members: [Member]) async throws -> Reply {
        var request = post
        request.httpBody = try JSONEncoder().encode(Body(scanId: bundleID, files: members))
        let (data, response) = try await transport.data(for: request)
        guard response.statusCode == 200 else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(Reply.self, from: data)
      }
      var result = Plan()
      func accept(_ offered: [Member], _ reply: Reply) {
        let held = Set(reply.have)
        for file in offered where held.contains(file) {
          if let hash = file.sha256 { result.omitting[file.path] = hash }
        }
      }
      let first = try await ask(files)
      accept(files, first)
      if first.videoPieces == true, let video = manifest.files.first(where: { $0.path == "rgb.mov" }) {
        let (pieces, whole) = try movie(video, in: bundle)
        let second = try await ask(pieces)
        guard second.videoPieces == true else { return result }
        accept(pieces, second)
        result.movieSHA256 = whole
      }
      return result
    } catch { return Plan() }
  }
}
