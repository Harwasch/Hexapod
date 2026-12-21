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
  var requests: [URLRequest] = []
  init(status: Int = 200, have: String) {
    self.status = status
    self.have = have
  }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    return (Data(#"{"have":\#(have)}"#.utf8),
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
@Test func uploadLeavesOutOnlyWhatTheServerAlreadyHolds() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest) = try recording(root)
  let scan = UUID(uuidString: folder.lastPathComponent)!
  let uploads = root.appendingPathComponent("Uploads/" + folder.lastPathComponent)
  let server = DiffServer(have: #"[{"path":"rgb.mov","bytes":2000},{"path":"depth_00000000.bin","bytes":9},{"path":"frames.jsonl","bytes":\#(manifest.files.first { $0.path == "frames.jsonl" }!.bytes)}]"#)
  let phone = PhoneInstance(store: MemoryInstances())
  let api = URL(string: "https://api.example.invalid/api/v1")!
  let omit = await UploadDiff.omitted(bundle: folder, uploads: uploads, api: api, bundleID: scan,
    token: "k", transport: server, phone: phone)
  // Wrong size and essential metadata always travel.
  #expect(omit == ["rgb.mov"])
  let sent = try #require(await server.requests.first)
  #expect(sent.url?.path == "/api/v1/captures/bundles/\(scan.uuidString.lowercased())/diff")
  #expect(sent.value(forHTTPHeaderField: PhoneHistory.header) == phone.id(for: api))
  let body = try #require(try JSONSerialization.jsonObject(with: sent.httpBody!) as? [String: Any])
  #expect((body["files"] as? [[String: Any]])?.count == manifest.files.count)
  // The decision is kept, so a retry builds the same archive without asking again.
  let again = await UploadDiff.omitted(bundle: folder, uploads: uploads, api: api, bundleID: scan,
    token: "k", transport: server, phone: phone)
  let asked = await server.requests.count
  #expect(again == omit && asked == 1)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
  #expect(try CaptureArchive.readManifest(from: archive) == manifest)
  let full = root.appendingPathComponent("full.hexcap")
  try CaptureArchive.write(bundle: folder, to: full)
  let small = try #require(try archive.resourceValues(forKeys: [.fileSizeKey]).fileSize)
  let large = try #require(try full.resourceValues(forKeys: [.fileSizeKey]).fileSize)
  #expect(large - small == 512 + 2048)
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
}

@Test(arguments: [404, 500]) func missingDiffUploadsEverything(status: Int) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _) = try recording(root)
  let uploads = root.appendingPathComponent("Uploads/x")
  let omit = await UploadDiff.omitted(bundle: folder, uploads: uploads,
    api: URL(string: "https://api.example.invalid/api/v1")!, bundleID: UUID(), token: "k",
    transport: DiffServer(status: status, have: #"[{"path":"rgb.mov","bytes":2000}]"#),
    phone: PhoneInstance(store: MemoryInstances()))
  #expect(omit.isEmpty)
  #expect(!FileManager.default.fileExists(atPath: uploads.appendingPathComponent(UploadDiff.file).path))
}
