import Capture
import Foundation
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// The API's segment, bucket and diff routes in memory, with an in-flight gauge.
private actor SegmentServer: APITransport {
  var diffStatus = 200
  var meshChunks = 0
  var inFlight = 0
  var maxInFlight = 0
  private var begun: [String: [[String: Any]]] = [:]
  private(set) var held: [String: UInt64] = [:]
  private(set) var payloads = 0
  init(diffStatus: Int = 200, meshChunks: Int = 0) {
    self.diffStatus = diffStatus
    self.meshChunks = meshChunks
  }

  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    inFlight += 1
    maxInFlight = max(maxInFlight, inFlight)
    defer { inFlight -= 1 }
    try await Task.sleep(for: .milliseconds(2))
    let url = request.url!
    func reply(_ status: Int, _ body: Any = [String: Any](), headers: [String: String]? = nil)
      throws -> (Data, HTTPURLResponse) {
      (try JSONSerialization.data(withJSONObject: body),
       HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: headers)!)
    }
    let body = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
    if url.host == "bucket.example.invalid" {
      #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
      #expect(request.value(forHTTPHeaderField: PhoneHistory.header) == nil)
      payloads += 1
      return try reply(200, headers: ["ETag": "\"e\""])
    }
    if url.lastPathComponent == "diff" {
      guard diffStatus == 200 else { return try reply(diffStatus) }
      let files = body?["files"] as? [[String: Any]] ?? []
      let have = files.filter { held[$0["path"] as! String] == ($0["bytes"] as? NSNumber)?.uint64Value }
      let chunks = (0..<meshChunks).map { ["id": "mesh:s:\($0)", "anchor": $0, "version": 1] }
      return try reply(200, ["have": have, "live": ["keyframes": [], "meshChunks": chunks, "depthFrames": []]])
    }
    if url.lastPathComponent == "complete" {
      let id = url.deletingLastPathComponent().lastPathComponent
      for member in begun[id] ?? [] {
        held[member["path"] as! String] = (member["bytes"] as! NSNumber).uint64Value
      }
      return try reply(200, ["status": "complete"])
    }
    #expect(request.httpMethod == "PUT" && request.value(forHTTPHeaderField: PhoneHistory.header) != nil)
    let id = url.lastPathComponent
    begun[id] = body?["members"] as? [[String: Any]]
    return try reply(200, [
      "segment": ["status": "in-progress"],
      "upload": ["parts": [["partNumber": 1, "url": "https://bucket.example.invalid/" + id]]],
    ])
  }
}

private let api = URL(string: "https://api.example.invalid/api/v1")!

private func depthFrame(_ index: Int) -> CaptureFrame {
  CaptureFrame(index: index, timestamp: Double(index) / 5, transform: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1],
    intrinsics: [100,0,50, 0,100,40, 0,0,1], imageWidth: 100, imageHeight: 80, trackingState: "normal",
    depth: DepthReference(file: String(format: "depth_%08d.f16", index),
      confidence: String(format: "depth_%08d.u8", index), width: 16, height: 12))
}

/// A recording of `frames` depth frames; each frame's two files are written first, as the recorder does.
private func recording(_ root: URL, frames: Int, mesh: Bool = false) throws -> (URL, CaptureManifest, [String]) {
  let folder = root.appendingPathComponent("Captures/" + UUID().uuidString)
  let writer = try CaptureBundleWriter(directory: folder, device: "fixture")
  try Data(repeating: 7, count: 2000).write(to: folder.appendingPathComponent("rgb.mov"))
  if mesh { try Data(repeating: 3, count: 900).write(to: folder.appendingPathComponent("mesh.ply")) }
  var names: [String] = []
  for index in 0..<frames {
    let frame = depthFrame(index)
    try Data(repeating: UInt8(index), count: 16 * 12 * 2).write(to: folder.appendingPathComponent(frame.depth!.file))
    try Data(repeating: UInt8(index), count: 16 * 12).write(to: folder.appendingPathComponent(frame.depth!.confidence))
    try writer.append(frame)
    names += [frame.depth!.file, frame.depth!.confidence]
  }
  return (folder, try writer.finish(), names)
}

/// Member names of a USTAR, read from its headers.
private func members(_ archive: URL) throws -> [String] {
  let data = try Data(contentsOf: archive)
  var names: [String] = []
  var offset = 0
  while offset + 512 <= data.count {
    let header = data[offset..<offset + 512]
    guard header.contains(where: { $0 != 0 }) else { break }
    names.append(String(decoding: header.prefix(100).prefix(while: { $0 != 0 }), as: UTF8.self))
    let size = Int(String(decoding: data[offset + 124..<offset + 135], as: UTF8.self), radix: 8)!
    offset += 512 + (size + 511) / 512 * 512
  }
  return names
}

private func uploader(_ folder: URL, _ server: SegmentServer, maxBytes: UInt64 = 4 << 20) -> LiveSegments {
  LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!, api: api,
    token: { "k" }, transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(maxBytes: maxBytes), sleep: { _ in await Task.yield() })
}

private func drain(_ live: LiveSegments, until count: Int) async throws {
  for _ in 0..<2000 where await live.sent.count < count { try await Task.sleep(for: .milliseconds(5)) }
}

@Test func liveSegmentsKeepOneUploadInFlightWhileTheScanRecords() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 12)
  let server = SegmentServer()
  // Small segments: many uploads, each three requests, offered from many threads at once.
  let live = uploader(folder, server, maxBytes: 4096)
  await withTaskGroup(of: Void.self) { group in
    for pair in stride(from: 0, to: names.count, by: 2) {
      group.addTask { live.closed(Array(names[pair..<pair + 2]) + ["rgb.mov", "frames.jsonl"]) }
    }
  }
  try await drain(live, until: names.count)
  await live.stop()
  #expect(Set(await live.sent) == Set(names))
  #expect(await server.maxInFlight == 1)
  #expect(await server.payloads > 1)
  // Video and the frame log never go up live.
  #expect(await server.held.keys.allSatisfy(LiveSegments.eligible))
}

@Test func halfTheDepthSentLiveLeavesOnlyTheRestForTheArchive() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest, names) = try recording(root, frames: 6)
  let server = SegmentServer()
  let live = uploader(folder, server)
  let half = Array(names.prefix(names.count / 2))
  live.closed(half)
  try await drain(live, until: half.count)
  await live.stop()
  #expect(Set(await server.held.keys) == Set(half))

  let uploads = root.appendingPathComponent("Uploads/" + folder.lastPathComponent)
  let omit = await UploadDiff.omitted(bundle: folder, api: api,
    bundleID: UUID(uuidString: folder.lastPathComponent)!, token: "k", transport: server,
    phone: PhoneInstance(store: MemoryInstances()))
  #expect(Set(omit.keys) == Set(half))
  #expect(omit.values.allSatisfy { $0.count == 64 })
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
  let sent = try members(archive)
  #expect(Set(sent) == Set(manifest.files.map(\.path)).subtracting(half).union(["manifest.json"]))
  // The manifest still lists every member, so the server knows what to put back.
  let sentManifest = try CaptureArchive.readManifest(from: archive)
  #expect(sentManifest.files.count == manifest.files.count)
  for file in sentManifest.files { #expect(file.sha256 == omit[file.path]) }
}

@Test func failedDiffUploadsEverythingEvenAfterLiveSegments() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest, names) = try recording(root, frames: 4, mesh: true)
  let server = SegmentServer(diffStatus: 503, meshChunks: 2)
  let live = uploader(folder, server)
  live.closed(names)
  try await drain(live, until: names.count)
  await live.stop()
  let uploads = root.appendingPathComponent("Uploads/x")
  let omit = await UploadDiff.omitted(bundle: folder, api: api,
    bundleID: UUID(uuidString: folder.lastPathComponent)!, token: "k", transport: server,
    phone: PhoneInstance(store: MemoryInstances()))
  #expect(omit.isEmpty)
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
  #expect(Set(try members(archive)) == Set(manifest.files.map(\.path)).union(["manifest.json"]))
}

@Test(arguments: [0, 3]) func meshSnapshotSurvivesPartialPreview(chunks: Int) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest, _) = try recording(root, frames: 2, mesh: true)
  let uploads = root.appendingPathComponent("Uploads/" + folder.lastPathComponent)
  let omit = await UploadDiff.omitted(bundle: folder, api: api,
    bundleID: UUID(uuidString: folder.lastPathComponent)!, token: "k",
    transport: SegmentServer(meshChunks: chunks), phone: PhoneInstance(store: MemoryInstances()))
  try FileManager.default.createDirectory(at: uploads, withIntermediateDirectories: true)
  let archive = uploads.appendingPathComponent("capture.hexcap")
  try PreparedArchive.ensure(bundle: folder, archive: archive, omitting: omit)
  let sent = try CaptureArchive.readManifest(from: archive)
  #expect(omit.isEmpty && sent == manifest && sent.fromLive == nil)
  #expect(try members(archive).contains("mesh.ply"))
}

@Test func onlyFinishedImmutableMembersAreEligible() {
  for name in ["depth_00000001.f32z", "depth_00000001.u8z", "depth_00000001.f32",
    "depth_00000001.f16", "depth_00000001.u8", "smooth_00000002.f16", "still_00000003.jpg"] {
    #expect(LiveSegments.eligible(name))
  }
  for name in ["rgb.mov", "frames.jsonl", "stills.json", "mesh.ply", "session.bin", "manifest.json",
    "shutters.bin", "../depth_1.f16", "depth_1.bin"] {
    #expect(!LiveSegments.eligible(name))
  }
}
