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

  /// Recheck storage for every new preparation. Once upload.json exists its
  /// multipart state owns a fixed archive, so the queue never calls us on resume.
  static func omitted(bundle: URL, api: URL, bundleID: UUID, token: String,
    transport: any APITransport = URLSessionAPITransport(), phone: PhoneInstance = .shared) async -> [String: String] {
    guard !token.isEmpty else { return [:] }
    do {
      let manifest = try CaptureArchive.transportManifest(bundle: bundle).manifest
      let files = try manifest.files.map {
        Member(path: $0.path, bytes: $0.bytes, sha256: try digest($0, in: bundle))
      }
      let url = api.appendingPathComponent("captures/bundles/" + bundleID.uuidString.lowercased() + "/diff")
      var post = SceneHTTP.request(url, token: token)
      post.timeoutInterval = 15
      post.setValue(PhoneHistory.instance(for: api, using: phone), forHTTPHeaderField: PhoneHistory.header)
      post.httpBody = try JSONEncoder().encode(Body(scanId: bundleID, files: files))
      let (data, response) = try await transport.data(for: post)
      guard response.statusCode == 200 else { return [:] }
      let held = Set(try JSONDecoder().decode(Reply.self, from: data).have)
      var omitted: [String: String] = [:]
      for file in files where held.contains(file) {
        if let digest = file.sha256 { omitted[file.path] = digest }
      }
      return omitted
    } catch { return [:] }
  }
}
