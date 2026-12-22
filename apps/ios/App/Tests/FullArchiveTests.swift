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
  let acceptsReplacement: Bool
  init(acceptsReplacement: Bool = false) { self.acceptsReplacement = acceptsReplacement }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let path = request.url!.path
    paths.append(path)
    if acceptsReplacement && path.hasSuffix("/bundle-upload") {
      struct Offer: Decodable { let bytes: Int }
      let bytes = try JSONDecoder().decode(Offer.self, from: request.httpBody!).bytes
      #expect(bytes > 5)
      let reply = #"{"id":"file","bytes":\#(bytes),"status":"complete"}"#
      return (Data(reply.utf8),
        HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
    }
    if acceptsReplacement && path.hasSuffix("/process-bundle") {
      if paths.contains(where: { $0.hasSuffix("/bundle-upload") }) {
        return (Data(#"{"id":"retry-job"}"#.utf8),
          HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
      }
      try await Task.sleep(for: .milliseconds(30))
    }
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
  #expect(try UploadState.load(from: uploads.appendingPathComponent("upload.json")).archiveIncomplete == true)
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
  queue.credential = { "" }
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

@Test(arguments: [true, false]) @MainActor
func fullArchiveRefineAndMonitorShareOneResetAndResumeAfterRelaunch(relaunch: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = try recording(root)
  let scan = try #require(UUID(uuidString: folder.lastPathComponent))
  let api = URL(string: "https://api.example.invalid/api/v1")!
  var state = try UploadState(bundleID: scan, name: "Room", totalBytes: 5)
  state.siteID = UUID()
  state.apiBase = api.absoluteString
  state.captureID = "capture-1"
  state.storedInCloud = true
  let capture = LocalCapture(directory: folder, upload: state)
  let uploads = capture.uploadDirectory
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let file = uploads.appendingPathComponent("upload.json")
  try state.save(to: file)
  let server = LostSegmentServer(acceptsReplacement: true)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  queue.apiRoot = { api }
  queue.credential = { relaunch ? "" : "k" }
  queue.uploadTransport = server
  queue.attach(try BundleUploader(directory: uploads, apiBase: api, token: { "k" }, transport: server), to: capture)
  // Two callers arrive before the first 409. Simulate a restart before rebuilding, too.
  async let button: Void? = try? queue.refineInCloud(capture)
  async let monitor: Void? = try? queue.refineInCloud(capture)
  _ = await (button, monitor)
  let active: CaptureUploadQueue
  if relaunch {
    #expect(await server.paths.count == 1)
    #expect(CloudRefineIntent.pending(for: capture))
    #expect(!FileManager.default.fileExists(atPath: file.path))
    active = CaptureUploadQueue(fixtureAPI: nil)
    active.apiRoot = { api }
    active.credential = { "k" }
    active.uploadTransport = server
    await active.resumeQueued(root: folder.deletingLastPathComponent(), models: ModelQueue(renderer: NoBuild()))
  } else {
    active = queue
  }
  for _ in 0..<200 where active.pendingRefinements.contains(capture.id) {
    try await Task.sleep(for: .milliseconds(10))
  }
  let stored = try UploadState.load(from: file)
  #expect(stored.bundleID == scan && stored.siteID == state.siteID && stored.jobID == "retry-job")
  #expect(!CloudRefineIntent.pending(for: capture))
  #expect(await server.paths.map { $0.split(separator: "/").last! } ==
    ["process-bundle", Substring(scan.uuidString), "bundle-upload", "process-bundle"])
}

private struct NoBuild: ModelRebuilding {
  func build(_ directory: URL, engine: ModelEngine,
    update: @escaping @Sendable (ModelUpdate) async -> Void) async throws {
    throw CaptureError.unsupported
  }
}

@Test @MainActor func fullArchiveRegistrationOutsideEnqueueWakesTheQueue() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = try recording(root)
  let scan = try #require(UUID(uuidString: folder.lastPathComponent))
  let api = URL(string: "https://api.example.invalid/api/v1")!
  var state = try UploadState(bundleID: scan, name: "Room", totalBytes: 5)
  state.siteID = UUID()
  state.apiBase = api.absoluteString
  state.captureID = "capture-1"
  let capture = LocalCapture(directory: folder, upload: state)
  let uploads = capture.uploadDirectory
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let file = uploads.appendingPathComponent("upload.json")
  try state.save(to: file)
  try Data("short".utf8).write(to: uploads.appendingPathComponent("capture.hexcap"))
  let first = LostSegmentServer()
  let retry = LostSegmentServer(acceptsReplacement: true)
  let uploader = try BundleUploader(directory: uploads, apiBase: api, token: { "k" }, transport: first)
  let queue = CaptureUploadQueue(fixtureAPI: nil)
  queue.apiRoot = { api }
  queue.credential = { "k" }
  queue.uploadTransport = retry
  queue.attach(uploader, to: capture)
  // Like a delegate-driven advance, the uploader has no enqueue caller to catch the error.
  do { try await uploader.resume() } catch UploadError.archiveIncomplete {}
  for _ in 0..<200 where queue.states[capture.id]?.uploadComplete != true {
    try await Task.sleep(for: .milliseconds(10))
  }
  #expect(await first.paths.count == 1)
  #expect(await retry.paths.count == 2)
  #expect(try UploadState.load(from: file).uploadComplete)
}
