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
  let advertise: Bool
  private var hold: CheckedContinuation<Void, Never>?
  private var blockPhoto = false
  func blockNextPhoto() { blockPhoto = true }
  var blocked: Bool { hold != nil }
  func releasePhoto() { hold?.resume(); hold = nil }
  var rejectPhoto = false
  func rejectPhotos() { rejectPhoto = true }
  var uploads: [Data] = []
  var diffStatus = 200
  var meshChunks = 0
  var inFlight = 0
  var maxInFlight = 0
  private var begun: [String: [[String: Any]]] = [:]
  private(set) var held: [String: UInt64] = [:]
  private(set) var payloads = 0
  init(diffStatus: Int = 200, meshChunks: Int = 0, advertise: Bool = false) {
    self.advertise = advertise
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
      uploads.append(request.httpBody!)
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
    if (begun[id]?.first?["path"] as? String)?.hasPrefix("photo_") == true {
      if rejectPhoto { return try reply(503) }
      if blockPhoto {
        blockPhoto = false
        await withCheckedContinuation { hold = $0 }
      }
    }
    return try reply(200, [
      "segment": ["status": "in-progress"],
      "upload": ["parts": [["partNumber": 1, "url": "https://bucket.example.invalid/" + id]]],
    ], headers: advertise ? ["X-Hex-Phone-Photos": "1"] : nil)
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

@Test(arguments: [false, true], [false, true])
func livePhotoRequiresBothSwitches(phone: Bool, server: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest, names) = try recording(root, frames: 1)
  let service = SegmentServer(advertise: server)
  let live = LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!,
    api: api, token: { "k" }, transport: service, phone: PhoneInstance(store: MemoryInstances()),
    photos: phone, sleep: { _ in await Task.yield() })
  #expect(!live.acceptsPhotos)
  await live.enqueue(names)
  try await drain(live, until: 2)
  let enabled = phone && server
  #expect(live.acceptsPhotos == enabled)
  let jpeg = Data([255,216,12,255,217])
  var invalid = depthFrame(0)
  invalid.depth = nil
  await live.photo(invalid, jpeg: jpeg)
  await live.photo(depthFrame(0), jpeg: jpeg)
  try await drain(live, until: enabled ? 4 : 2)
  await live.stop()
  #expect(!live.acceptsPhotos)
  let uploads = await service.uploads
  #expect(uploads.count == (enabled ? 2 : 1))
  let expected = try LiveSegments.body(names.map { ($0, $0.hasSuffix(".u8") ? 192 : 384) }, in: folder)
  #expect(uploads.first == expected)
  if enabled {
    let payload = try #require(uploads.last)
    let segment = root.appendingPathComponent("received")
    try payload.write(to: segment)
    #expect(try members(segment) == ["photo_00000000.jpg", "photo_00000000.json"])
    #expect(payload[512..<(512 + jpeg.count)] == jpeg)
    let json = payload.dropFirst(1536).prefix(while: { $0 != 0 })
    struct Metadata: Decodable { let frame: CaptureFrame; let sha256: String }
    let metadata = try JSONDecoder().decode(Metadata.self, from: Data(json))
    #expect(metadata.frame == depthFrame(0))
    #expect(metadata.sha256.count == 64)
  }
  #expect(try CaptureArchive.transportManifest(bundle: folder).manifest == manifest)
  #expect(await service.maxInFlight == 1)
}

@Test func rejectedPhotoDoesNotStopLiveDepth() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 2)
  let service = SegmentServer(advertise: true)
  await service.rejectPhotos()
  let live = LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!,
    api: api, token: { "k" }, transport: service, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(maxFailures: 1), photos: true, sleep: { _ in await Task.yield() })
  await live.enqueue(Array(names.prefix(2)))
  try await drain(live, until: 2)
  await live.photo(depthFrame(0), jpeg: Data([1]))
  await live.enqueue(Array(names.suffix(2)))
  try await drain(live, until: 4)
  #expect(!live.acceptsPhotos)
  #expect(await live.sent == names)
  await live.stop()
}

@Test func slowUploadKeepsOnlyNewestWaitingPhotoAheadOfRecoverableDepth() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 3)
  let service = SegmentServer(advertise: true)
  let live = LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!,
    api: api, token: { "k" }, transport: service, phone: PhoneInstance(store: MemoryInstances()),
    photos: true, sleep: { _ in await Task.yield() })
  await live.enqueue(Array(names.prefix(2)))
  try await drain(live, until: 2)
  await service.blockNextPhoto()
  await live.photo(depthFrame(0), jpeg: Data([1]))
  for _ in 0..<500 {
    if await service.blocked { break }
    try await Task.sleep(for: .milliseconds(5))
  }
  try #require(await service.blocked)
  await live.enqueue(Array(names.dropFirst(2)))
  await live.photo(depthFrame(1), jpeg: Data([2]))
  await live.photo(depthFrame(2), jpeg: Data([3]))
  await service.releasePhoto()
  try await drain(live, until: 10)
  await live.stop()
  let sent = await live.sent
  #expect(Array(sent.dropFirst(2).prefix(4)) == [
    "photo_00000000.jpg", "photo_00000000.json", "photo_00000002.jpg", "photo_00000002.json",
  ])
  #expect(sent.filter(LiveSegments.eligible) == names)
  #expect(await service.maxInFlight == 1)
}
