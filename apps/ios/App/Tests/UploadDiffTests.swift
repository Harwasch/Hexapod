import Capture
import Foundation
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private func frame(_ time: Double) -> CaptureFrame {
  CaptureFrame(index: 0, timestamp: time, transform: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1],
    intrinsics: [100,0,50, 0,100,40, 0,0,1], imageWidth: 100, imageHeight: 80, trackingState: "normal")
}

private actor DiffServer: APITransport {
  let status: Int
  let have: String
  let videoPieces: Bool
  var requests: [URLRequest] = []
  init(status: Int = 200, have: String, videoPieces: Bool = false) {
    self.videoPieces = videoPieces
    self.status = status
    self.have = have
  }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    let flag = videoPieces ? #","videoPieces":true"# : ""
    return (Data(#"{"have":\#(have)\#(flag)}"#.utf8),
      HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
  }
}

private func recording(_ root: URL) throws -> (URL, CaptureManifest) {
  let folder = root.appendingPathComponent("Captures/" + UUID().uuidString)
  let writer = try CaptureBundleWriter(directory: folder, device: "fixture")
  try Data(repeating: 7, count: 2000).write(to: folder.appendingPathComponent("rgb.mov"))
  try Data([1, 2]).write(to: folder.appendingPathComponent("depth_00000000.bin"))
  try writer.append(frame(0))
  return (folder, try writer.finish())
}

// Live first, no double streaming: what the server holds from the stream is not sent again.
@Test func sizeOnlyRepliesCannotOmitArchiveMembers() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest) = try recording(root)
  let scan = UUID(uuidString: folder.lastPathComponent)!
  let uploads = root.appendingPathComponent("Uploads/" + folder.lastPathComponent)
  let server = DiffServer(have: #"[{"path":"rgb.mov","bytes":2000},{"path":"depth_00000000.bin","bytes":9},{"path":"frames.jsonl","bytes":\#(manifest.files.first { $0.path == "frames.jsonl" }!.bytes)}]"#)
  let phone = PhoneInstance(store: MemoryInstances())
  let api = URL(string: "https://api.example.invalid/api/v1")!
  let omit = await UploadDiff.plan(bundle: folder, api: api, bundleID: scan,
    token: "k", transport: server, phone: phone).omitting
  // Wrong size and essential metadata always travel.
  #expect(omit.isEmpty)
  let sent = try #require(await server.requests.first)
  #expect(sent.url?.path == "/api/v1/captures/bundles/\(scan.uuidString.lowercased())/diff")
  #expect(sent.value(forHTTPHeaderField: PhoneHistory.header) == phone.id(for: api))
  let body = try #require(try JSONSerialization.jsonObject(with: sent.httpBody!) as? [String: Any])
  #expect((body["files"] as? [[String: Any]])?.count == manifest.files.count)
  // Before multipart state exists, a previous answer can go stale.
  let again = await UploadDiff.plan(bundle: folder, api: api, bundleID: scan,
    token: "k", transport: server, phone: phone).omitting
  let asked = await server.requests.count
  #expect(again == omit && asked == 2)
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
  #expect(try CaptureArchive.readManifest(from: archive) == manifest)
  let full = root.appendingPathComponent("full.hexcap")
  try CaptureArchive.write(bundle: folder, to: full)
  let small = try #require(try archive.resourceValues(forKeys: [.fileSizeKey]).fileSize)
  let large = try #require(try full.resourceValues(forKeys: [.fileSizeKey]).fileSize)
  #expect(large == small)
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
}

@Test(arguments: [404, 500]) func missingDiffUploadsEverything(status: Int) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _) = try recording(root)
  let uploads = root.appendingPathComponent("Uploads/x")
  let omit = await UploadDiff.plan(bundle: folder,
    api: URL(string: "https://api.example.invalid/api/v1")!, bundleID: UUID(), token: "k",
    transport: DiffServer(status: status, have: #"[{"path":"rgb.mov","bytes":2000}]"#),
    phone: PhoneInstance(store: MemoryInstances())).omitting
  #expect(omit.isEmpty)
  #expect(!FileManager.default.fileExists(atPath: uploads.appendingPathComponent("diff.json").path))
}

@Test(arguments: [false, true], [false, true])
func movieDiffCompatibility(phone: Bool, server: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _) = try recording(root)
  let scan = UUID(uuidString: folder.lastPathComponent)!
  let service = DiffServer(have: "[]", videoPieces: server)
  let archive = root.appendingPathComponent("movie.hexcap")
  if phone {
    let plan = await UploadDiff.plan(bundle: folder, api: URL(string: "https://api.example.invalid")!,
      bundleID: scan, token: "k", transport: service, phone: PhoneInstance(store: MemoryInstances()))
    try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: plan.omitting, movieSHA256: plan.movieSHA256)
  } else {
    // A legacy phone ignores the extra reply field and always archives the whole movie.
    struct OldReply: Decodable { let have: [String] }
    let (data, _) = try await service.data(for: URLRequest(url: URL(string: "https://api.example.invalid")!))
    #expect(try JSONDecoder().decode(OldReply.self, from: data).have.isEmpty)
    try CaptureArchive.write(bundle: folder, to: archive)
  }
  let split = phone && server
  #expect(await service.requests.count == (split ? 2 : 1))
  let hash = UploadDiff.digest(Data(repeating: 7, count: 2000))
  let movie = try #require(try CaptureArchive.readManifest(from: archive).files.first { $0.path == "rgb.mov" })
  #expect(movie.sha256 == (split ? hash : nil))
  let data = try Data(contentsOf: archive)
  #expect((data.range(of: Data("rgb.mov.part_00000000".utf8)) != nil) == split)
  #expect((data.range(of: Data("rgb.mov\0".utf8)) != nil) == !split)
}

@Test func finishedMovieHashesEachPieceAndRejectsAStaleHeader() async throws {
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: folder) }
  let writer = try CaptureBundleWriter(directory: folder, device: "fixture")
  let movie = folder.appendingPathComponent("rgb.mov")
  try Data(count: 8 << 20).write(to: movie)
  let file = try FileHandle(forWritingTo: movie)
  try file.seekToEnd()
  try file.write(contentsOf: Data("123".utf8))
  try file.close()
  try writer.append(frame(0))
  _ = try writer.finish()
  let full = "bb9f8df61474d25e71fa00722318cd387396ca1736605e1248821cc0de3d3af8"
  let tail = "a665a45920422f9d417e4867efdc4fb8a04a1f3fff1fa07e998e86f7f7a27ae3"
  let server = DiffServer(have: """
    [{"path":"rgb.mov.part_00000000","bytes":4194304,"sha256":"\(tail)"},
     {"path":"rgb.mov.part_00000001","bytes":4194304,"sha256":"\(full)"}]
    """, videoPieces: true)
  let plan = await UploadDiff.plan(bundle: folder, api: URL(string: "https://api.example.invalid")!,
    bundleID: UUID(), token: "k", transport: server, phone: PhoneInstance(store: MemoryInstances()))
  #expect(plan.omitting == ["rgb.mov.part_00000001": full])
  #expect(plan.movieSHA256 == "4e8555708a0a12f1d309ad4a3545f76e646c2cab3841947ddd544790c46d1603")
  let body = try #require(await server.requests.last?.httpBody)
  struct Query: Decodable { let files: [BundleFile] }
  let pieces = try JSONDecoder().decode(Query.self, from: body).files
  #expect(pieces.map(\.bytes) == [4194304, 4194304, 3])
  #expect(pieces.map(\.sha256) == [full, full, tail])
}
