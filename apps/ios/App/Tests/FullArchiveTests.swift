import Capture
import Foundation
import Networking
import Testing
import Upload
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private func frame(_ time: Double) -> CaptureFrame {
  CaptureFrame(index: 0, timestamp: time, transform: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1],
    intrinsics: [100,0,50, 0,100,40, 0,0,1], imageWidth: 100, imageHeight: 80, trackingState: "normal")
}

/// Answers the bundle begin, then refuses the archive as the server does once storage
/// lost a promised live segment.
private actor LostSegmentServer: APITransport {
  var paths: [String] = []
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let path = request.url!.path
    paths.append(path)
    let refused = path.hasSuffix("/bundle-upload") || path.hasSuffix("/process-bundle")
    let body = refused
      ? #"{"title":"Conflict","status":409,"detail":"upload the full archive","code":"archive_incomplete"}"#
      : #"{"id":"capture-1"}"#
    return (Data(body.utf8),
      HTTPURLResponse(url: request.url!, statusCode: refused ? 409 : 200, httpVersion: nil, headerFields: nil)!)
  }
}

private let depth = "depth_00000000.f16"

private func recording(_ root: URL) throws -> URL {
  let folder = root.appendingPathComponent("Captures/" + UUID().uuidString)
  let writer = try CaptureBundleWriter(directory: folder, device: "fixture")
  try Data(repeating: 7, count: 2000).write(to: folder.appendingPathComponent("rgb.mov"))
  try Data(repeating: 3, count: 4096).write(to: folder.appendingPathComponent(depth))
  try writer.append(frame(0))
  _ = try writer.finish()
  return folder
}

private func size(_ url: URL) throws -> Int {
  try #require(try url.resourceValues(forKeys: [.fileSizeKey]).fileSize)
}

@Test @MainActor func lostLiveSegmentRebuildsTheFullArchiveUnderTheSameBundle() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = try recording(root)
  let scan = try #require(UUID(uuidString: folder.lastPathComponent))
  let capture = LocalCapture(directory: folder, upload: nil)
  let uploads = capture.uploadDirectory
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  #expect(FullArchive.mayOmit(in: uploads))
  // The diff vouched for the depth member, so the first archive left it out.
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: [depth: String(repeating: "a", count: 64)])
  let short = try size(archive)
  let api = URL(string: "https://api.example.invalid/api/v1")!
  let server = LostSegmentServer()
  let place = try BundlePlacement(latitude: 37.5, longitude: -122.2, uncertaintyM: 5)
  let uploader = try BundleUploader(directory: uploads, archive: archive, scanID: scan,
    placement: .explicit(place), apiBase: api, token: { "k" }, transport: server)
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  try Data().write(to: uploads.appendingPathComponent("part-2.body"))
  try Data().write(to: uploads.appendingPathComponent("upload.rejected-1.json"))

  // The archive registration is a clear terminal answer, never an ordinary 409.
  var refused = false
  do { try await uploader.resume() } catch UploadError.archiveIncomplete { refused = true }
  #expect(refused)
  #expect(await server.paths.last?.hasSuffix("/bundle-upload") == true)

  let queue = CaptureUploadQueue(fixtureAPI: nil)
  queue.attach(uploader, to: capture)
  await queue.requireFullArchive(capture)
  let left = Set(try FileManager.default.contentsOfDirectory(atPath: uploads.path))
  // Upload state, short archive and staged bodies are gone. Kept history stays.
  #expect(left.isSuperset(of: [FullArchive.marker, "upload.rejected-1.json"]))
  #expect(left.isDisjoint(with: ["upload.json", "capture.hexcap", "part-2.body"]))
  // The marker outlives the next upload.json: this scan never asks the diff again.
  #expect(!FullArchive.mayOmit(in: uploads))

  try PreparedArchive.ensure(bundle: folder, archive: archive)
  let manifest = try CaptureArchive.readManifest(from: archive)
  #expect(manifest.files.allSatisfy { $0.sha256 == nil })
  #expect(manifest.files.contains { $0.path == depth })
  let full = try size(archive)
  #expect(full > short)
  let rebuilt = try BundleUploader(directory: uploads, archive: archive, scanID: scan,
    placement: .explicit(place), apiBase: api, token: { "k" }, transport: server)
  let state = await rebuilt.snapshot
  #expect(state.bundleID == scan && state.totalBytes == UInt64(full))
  #expect(!FullArchive.mayOmit(in: uploads))
}

@Test func onlyAFirstPreparationMayOmit() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  #expect(FullArchive.mayOmit(in: root))
  try Data("{}".utf8).write(to: root.appendingPathComponent("upload.json"))
  #expect(!FullArchive.mayOmit(in: root))
  // A crash between marker and cleanup still leaves only a full rebuild.
  try FullArchive.require(in: root)
  #expect(throws: UploadError.self) { try FullArchive.require(in: root) }
  #expect(!FileManager.default.fileExists(atPath: root.appendingPathComponent("upload.json").path))
  #expect(!FullArchive.mayOmit(in: root))
}

@Test @MainActor func refineAnswerIncompleteStartsTheFullUploadAndKeepsTheIntent() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = try recording(root)
  let scan = try #require(UUID(uuidString: folder.lastPathComponent))
  let capture = LocalCapture(directory: folder, upload: nil)
  let uploads = capture.uploadDirectory
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let api = URL(string: "https://api.example.invalid/api/v1")!
  // A short archive the server stored before storage lost its live segment.
  var state = try UploadState(bundleID: scan, name: "Room", totalBytes: 5)
  state.apiBase = api.absoluteString
  state.captureID = "capture-1"
  state.storedInCloud = true
  try state.save(to: uploads.appendingPathComponent("upload.json"))
  try Data("short".utf8).write(to: uploads.appendingPathComponent("capture.hexcap"))
  let server = LostSegmentServer()
  let uploader = try BundleUploader(directory: uploads, apiBase: api, token: { "k" }, transport: server)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  queue.apiRoot = { api }
  queue.attach(uploader, to: capture)

  var refused = false
  do { try await queue.refineInCloud(capture) } catch UploadError.archiveIncomplete { refused = true }
  #expect(refused)
  #expect(await server.paths == ["/api/v1/captures/capture-1/process-bundle"])
  let left = Set(try FileManager.default.contentsOfDirectory(atPath: uploads.path))
  #expect(left.contains(FullArchive.marker))
  #expect(left.isDisjoint(with: ["upload.json", "capture.hexcap"]))
  #expect(!FullArchive.mayOmit(in: uploads))
}

@Test @MainActor func fullArchiveResetRetainsManualSiteAndIgnoresStaleCompletedRow() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = try recording(root)
  let scan = try #require(UUID(uuidString: folder.lastPathComponent))
  var short = try UploadState(bundleID: scan, name: "Manual site", totalBytes: 5)
  short.storedInCloud = true
  short.siteID = UUID()
  let row = LocalCapture(directory: folder, upload: short)
  let uploads = row.uploadDirectory
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let file = uploads.appendingPathComponent("upload.json")
  try short.save(to: file)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  await queue.requireFullArchive(row)
  #expect(!FileManager.default.fileExists(atPath: file.path))
  #expect(try UploadState.load(from: uploads.appendingPathComponent(FullArchive.marker)) == short)
  #expect(queue.presentation(for: row, backgrounded: false).phase != .stored)
  #expect(!queue.canDelete(row))
  // A second reset must not discard the new upload's state.
  let full = try UploadState(bundleID: scan, name: short.name, totalBytes: 100)
  try full.save(to: file)
  #expect(throws: UploadError.self) { try FullArchive.require(in: uploads) }
  #expect(try UploadState.load(from: file) == full)
}

@Test @MainActor func fullArchiveResetKeepsEvidenceWhenAMemberIsMissing() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = try recording(root)
  let row = LocalCapture(directory: folder, upload: nil)
  let uploads = row.uploadDirectory
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: [depth: String(repeating: "a", count: 64)])
  let file = uploads.appendingPathComponent("upload.json")
  try UploadState(name: "Room", totalBytes: UInt64(size(archive))).save(to: file)
  try FileManager.default.removeItem(at: folder.appendingPathComponent("rgb.mov"))
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  await queue.requireFullArchive(row)
  #expect(FileManager.default.fileExists(atPath: file.path))
  #expect(FileManager.default.fileExists(atPath: archive.path))
}
