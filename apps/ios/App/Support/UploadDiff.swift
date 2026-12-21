import Capture
import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Live first, then only the rest. Before a new archive is built, ask the server
/// which recording members it already holds (the live segments `LiveSegments` sent
/// while recording), and leave those out. Any failure (endpoint missing, offline,
/// malformed) uploads everything.
///
/// `POST /api/v1/captures/bundles/{bundleId}/diff` with the phone bearer and
/// `X-Hex-Phone-Instance`, body `{scanId, files: [{path, bytes}]}` (the manifest
/// inventory). 200 `{have: [{path, bytes}], live: {meshChunks, ...}}`. Read-only and
/// retry-safe. `mesh.ply` is also left out once the live stream carried mesh chunks:
/// reconstruction never reads it, and the manifest names it in `fromLive`.
enum UploadDiff {
  static let file = "diff.json"

  /// Small metadata the pipeline always reads from the archive itself.
  static func essential(_ path: String, manifest: CaptureManifest) -> Bool {
    path == manifest.frameLog || path == manifest.stillLog || path == manifest.locationLog
      || ["area.json", "capture-info.json"].contains(path)
  }

  struct Member: Codable, Equatable, Sendable {
    let path: String
    let bytes: UInt64
  }
  struct Chunk: Codable, Equatable, Sendable {
    let id: String
  }
  struct Live: Codable, Equatable, Sendable {
    var meshChunks: [Chunk]?
  }
  struct Reply: Codable, Equatable, Sendable {
    var have: [Member]
    var live: Live?
  }

  /// Leave out only members the server holds at the recorded size, and the LiDAR
  /// snapshot once live mesh chunks arrived.
  static func omitted(_ manifest: CaptureManifest, reply: Reply) -> Set<String> {
    let held = Set(reply.have.map { "\($0.path)\u{0}\($0.bytes)" })
    let files = manifest.transported.files
    var result = Set(files.filter {
      !essential($0.path, manifest: manifest) && held.contains("\($0.path)\u{0}\($0.bytes)")
    }.map(\.path))
    if reply.live?.meshChunks?.isEmpty == false {
      result.formUnion(Set(files.map(\.path)).intersection(CaptureArchive.liveOnly))
    }
    return result
  }

  static func request(api: URL, bundleID: UUID, manifest: CaptureManifest, token: String,
    phone: PhoneInstance = .shared) throws -> URLRequest {
    struct Body: Encodable {
      let scanId: UUID
      let files: [Member]
    }
    let url = api.appendingPathComponent("captures/bundles/" + bundleID.uuidString.lowercased() + "/diff")
    var post = SceneHTTP.request(url, token: token)
    post.timeoutInterval = 15
    post.setValue(PhoneHistory.instance(for: api, using: phone), forHTTPHeaderField: PhoneHistory.header)
    post.httpBody = try JSONEncoder().encode(Body(scanId: bundleID,
      files: manifest.transported.files.map { Member(path: $0.path, bytes: $0.bytes) }))
    return post
  }

  /// The members to leave out of this scan's archive, decided once and kept with the
  /// upload so a retry or relaunch builds the same archive.
  static func omitted(bundle: URL, uploads: URL, api: URL, bundleID: UUID, token: String,
    transport: any APITransport = URLSessionAPITransport(), phone: PhoneInstance = .shared) async -> Set<String> {
    let saved = uploads.appendingPathComponent(file)
    guard let manifest = try? CaptureArchive.transportManifest(bundle: bundle).manifest else { return [] }
    if let data = try? Data(contentsOf: saved), let reply = try? JSONDecoder().decode(Reply.self, from: data) {
      return omitted(manifest, reply: reply)
    }
    guard !token.isEmpty,
      let request = try? request(api: api, bundleID: bundleID, manifest: manifest, token: token, phone: phone),
      let (data, response) = try? await transport.data(for: request), response.statusCode == 200,
      let reply = try? JSONDecoder().decode(Reply.self, from: data)
    else { return [] }
    try? FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
    try? JSONEncoder().encode(reply).write(to: saved, options: .atomic)
    return omitted(manifest, reply: reply)
  }
}
