import Capture
import Foundation
import Networking
import PhoneTrain
import Synchronization
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// The API's segment, bucket and diff routes in memory, with an in-flight gauge.
private actor SegmentServer: APITransport {
  let advertise: Bool
  let videoPieces: Bool?
  private(set) var registrations: [[String]] = []
  private var hold: CheckedContinuation<Void, Never>?
  private var blockPhoto = false
  func blockNextPhoto() { blockPhoto = true }
  var blocked: Bool { hold != nil }
  func releasePhoto() { hold?.resume(); hold = nil }
  var rejectPhoto = false
  func rejectPhotos() { rejectPhoto = true }
  enum Stage { case registration, upload }
  private var pause: Stage?
  private var progress: (@Sendable () -> Void)?
  var paused: Bool { progress != nil }
  func pause(at stage: Stage) { pause = stage }
  func advanceUpload() { progress?() }
  func resume() { pause = nil }

  func data(for request: URLRequest, onProgress: @escaping @Sendable () -> Void)
    async throws -> (Data, HTTPURLResponse) {
    let stage: Stage = request.url?.host == "bucket.example.invalid" ? .upload : .registration
    if pause == stage {
      progress = onProgress
      defer { progress = nil }
      while pause != nil { try await Task.sleep(for: .milliseconds(5)) }
    }
    return try await respond(to: request)
  }

  var uploads: [Data] = []
  private var lostReplies = 0
  func loseCompletions(_ count: Int) { lostReplies = count }
  var distinctIDs: Int { begun.count }
  var diffStatus = 200
  var meshChunks = 0
  var inFlight = 0
  var maxInFlight = 0
  private var begun: [String: [[String: Any]]] = [:]
  private(set) var held: [String: UInt64] = [:]
  private(set) var payloads = 0
  init(diffStatus: Int = 200, meshChunks: Int = 0, advertise: Bool = false, videoPieces: Bool? = nil) {
    self.videoPieces = videoPieces
    self.advertise = advertise
    self.diffStatus = diffStatus
    self.meshChunks = meshChunks
  }

  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    try await data(for: request, onProgress: {})
  }

  private func respond(to request: URLRequest) async throws -> (Data, HTTPURLResponse) {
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
      if lostReplies > 0 {
        lostReplies -= 1
        throw URLError(.networkConnectionLost)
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
    registrations.append(begun[id]?.compactMap { $0["path"] as? String } ?? [])
    var segment: [String: Any] = ["status": "in-progress"]
    segment["videoPieces"] = videoPieces
    return try reply(200, [
      "segment": segment,
      "upload": ["parts": [["partNumber": 1, "url": "https://bucket.example.invalid/" + id]]],
    ], headers: advertise ? ["X-Hex-Phone-Photos": "1"] : nil)
  }
}

private let api = URL(string: "https://api.example.invalid/api/v1")!

private func depthFrame(_ index: Int) -> Capture.CaptureFrame {
  Capture.CaptureFrame(index: index, timestamp: Double(index) / 5, transform: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1],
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

/// A budget whose clock stands still never adds a second upload, however slow the machine is.
private func oneLane() -> ScanUplink {
  let start = ContinuousClock.now
  return ScanUplink(now: { start })
}

/// A link that always measures fast: every look at the clock is a millisecond later.
/// Photos stop on a slow link, and a loaded machine looks like one.
private func fastLink() -> @Sendable () -> ContinuousClock.Instant {
  let time = Mutex(ContinuousClock.now)
  return { time.withLock { $0 += .milliseconds(1); return $0 } }
}

private func uploader(_ folder: URL, _ server: SegmentServer, maxBytes: UInt64 = 4 << 20,
  uplink: ScanUplink? = nil) -> LiveSegments {
  LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!, api: api,
    token: { "k" }, transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(maxBytes: maxBytes), uplink: uplink, sleep: { _ in await Task.yield() })
}

private func drain(_ live: LiveSegments, until count: Int) async throws {
  for _ in 0..<6000 where await live.sent.count < count { try await Task.sleep(for: .milliseconds(5)) }
}

@Test func liveSegmentsKeepOneUploadInFlightWhileTheScanRecords() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 12)
  let server = SegmentServer()
  // Small segments: many uploads, each three requests, offered from many threads at once.
  let live = uploader(folder, server, maxBytes: 4096, uplink: oneLane())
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
  let omit = await UploadDiff.plan(bundle: folder, api: api,
    bundleID: UUID(uuidString: folder.lastPathComponent)!, token: "k", transport: server,
    phone: PhoneInstance(store: MemoryInstances())).omitting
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
  let omit = await UploadDiff.plan(bundle: folder, api: api,
    bundleID: UUID(uuidString: folder.lastPathComponent)!, token: "k", transport: server,
    phone: PhoneInstance(store: MemoryInstances())).omitting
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
  let omit = await UploadDiff.plan(bundle: folder, api: api,
    bundleID: UUID(uuidString: folder.lastPathComponent)!, token: "k",
    transport: SegmentServer(meshChunks: chunks), phone: PhoneInstance(store: MemoryInstances())).omitting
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

@Test(arguments: [false, true])
func recordingOffersOnlyEligibleFramesWhenAdvertised(server: Bool) {
  func offers(_ frame: Capture.CaptureFrame, model: Bool = false, video: Bool = true) -> Bool {
    shouldOfferScanPhoto(frame, model: model, recordVideo: video, server: server)
  }
  var frame = depthFrame(0)
  #expect(offers(frame) == server)
  #expect(!offers(frame, model: true))
  #expect(!offers(frame, video: false))
  frame.trackingState = "limited"
  #expect(!offers(frame))
  frame.trackingState = "normal"
  frame.depth = nil
  #expect(!offers(frame))
}

@Test(arguments: [false, true])
func livePhotoRequiresServerSupport(server: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, manifest, names) = try recording(root, frames: 1)
  let service = SegmentServer(advertise: server)
  let live = LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!,
    api: api, token: { "k" }, transport: service, phone: PhoneInstance(store: MemoryInstances()),
    uplink: oneLane(), now: fastLink(), sleep: { _ in await Task.yield() })
  #expect(!live.acceptsPhotos)
  await live.enqueue(names)
  try await drain(live, until: 2)
  let enabled = server
  #expect(live.acceptsPhotos == enabled)
  let jpeg = Data([255,216,12,255,217])
  var invalid = depthFrame(0)
  invalid.depth = nil
  await live.photo(invalid, jpeg: jpeg)
  // Its own frame, one with depth, one too soon after it and one without depth.
  var frames = [0, 5, 6, 7].map(depthFrame)
  for (index, time) in [0, 0.5, 0.55, 0.9].enumerated() { frames[index].timestamp = time }
  frames[3].depth = nil
  for frame in frames { await live.track(frame) }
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
    struct Metadata: Decodable {
      let frame: Capture.CaptureFrame
      let sha256: String
      let between: [Capture.CaptureFrame]
    }
    let metadata = try JSONDecoder().decode(Metadata.self, from: Data(json))
    #expect(metadata.frame == depthFrame(0))
    #expect(metadata.sha256.count == 64)
    #expect(metadata.between == [frames[1]])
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
    policy: .init(maxPhotoFailures: 1), now: fastLink(), sleep: { _ in await Task.yield() })
  await live.enqueue(Array(names.prefix(2)))
  try await drain(live, until: 2)
  await live.photo(depthFrame(0), jpeg: Data([1]))
  await live.enqueue(Array(names.suffix(2)))
  try await drain(live, until: 4)
  #expect(!live.acceptsPhotos)
  #expect(await live.sent == names)
  await live.stop()
}

@Test func latestWaitingPhotoPrecedesOrdinaryDepth() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 3)
  let service = SegmentServer(advertise: true)
  let live = LiveSegments(bundle: folder, bundleID: UUID(uuidString: folder.lastPathComponent)!,
    api: api, token: { "k" }, transport: service, phone: PhoneInstance(store: MemoryInstances()),
    uplink: oneLane(), now: fastLink(), sleep: { _ in await Task.yield() })
  await live.enqueue(Array(names.prefix(2)))
  try await drain(live, until: 2)
  await service.blockNextPhoto()
  await live.photo(depthFrame(0), jpeg: Data([1]))
  for _ in 0..<6000 {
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
  try #require(sent.count == 10)
  #expect(Array(sent[2..<4]) == ["photo_00000000.jpg", "photo_00000000.json"])
  #expect(sent[4] == "photo_00000002.jpg")
  #expect(sent.filter { $0.hasPrefix("photo_") } == [
    "photo_00000000.jpg", "photo_00000000.json", "photo_00000002.jpg", "photo_00000002.json",
  ])
  #expect(Set(sent.filter(LiveSegments.eligible)) == Set(names))
  #expect(Array(sent[6..<8]) == Array(names.suffix(2)))
  #expect(await service.maxInFlight == 1)
}

/// Run the real picker, uploader and batch timer on a virtual clock. Scale the
/// wire bytes and bandwidth together by 32 to avoid hashing GBs in debug builds.
/// One 3072-byte depth member models ~98 kB per frame, at 15 fps.
private final class ScanClock: @unchecked Sendable {
  private let lock = NSLock()
  private var time = ContinuousClock.now
  var now: ContinuousClock.Instant { lock.withLock { time } }
  func advance(_ duration: Duration) { lock.withLock { time += duration } }
}

private actor ScanLink: APITransport {
  nonisolated let clock = ScanClock()
  private let start: ContinuousClock.Instant
  private let mbps: Int
  private let slowAfterMinute: Bool
  private var frame = 0
  private var picker = LivePhotoPicker<Int>()
  private weak var live: LiveSegments?
  private(set) var depth = [Int](repeating: 0, count: 4)
  private(set) var photos = [Int](repeating: 0, count: 4)
  private(set) var depthFrames = 0
  private(set) var picked = 0
  private(set) var attempts = 0
  private(set) var finished = false

  init(_ mbps: Int, slowAfterMinute: Bool) {
    self.mbps = mbps
    self.slowAfterMinute = slowAfterMinute
    start = clock.now
  }

  func record(_ live: LiveSegments) async {
    self.live = live
    frame = 1
    await live.enqueue([depthFrame(0).depth!.file])
  }

  private var elapsed: Double {
    start.duration(to: clock.now) / .seconds(1)
  }

  func advance(_ duration: Duration) async throws {
    guard !finished else { throw CancellationError() }
    clock.advance(duration)
    guard let live, elapsed < 240 else {
      finished = true
      throw CancellationError()
    }
    // Frames arrive during each send and batch interval. The queue stays populated
    // even when no suitable peak is ready.
    while !finished && Double(frame) / 15 <= elapsed {
      let i = frame
      frame += 1
      let metadata = depthFrame(i)
      await live.enqueue([metadata.depth!.file])
      guard let rate = live.photoRate else { continue }
      var pose = metadata.transform
      pose[3] = Double(i) * 0.02
      if let index = picker.offer(i, time: Double(i) / 15, transform: pose,
        score: i % 5 == 2 ? 3 : 1, maxRate: rate) {
        picked += 1
        let size = picked.isMultiple(of: 2) ? 2_000_000 : 2_500_000
        await live.photo(depthFrame(index), jpeg: Data(count: size / 32))
      }
    }
  }

  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let url = request.url!
    let reply = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil,
      headerFields: ["X-Hex-Phone-Photos": "1", "ETag": "e"])!
    if url.host == "bucket.invalid" {
      let payload = request.httpBody!
      let photo = payload.starts(with: "photo_".utf8)
      if photo { attempts += 1 }
      let speed = slowAfterMinute && elapsed >= 60 ? 8 : mbps
      let seconds = Double(payload.count * 32 * 8) / Double(speed * 1_000_000)
      try await advance(.seconds(seconds))
      guard !finished else { throw CancellationError() }
      let minute = Int(elapsed / 60)
      if photo {
        photos[minute] += 1
      } else {
        depth[minute] += 1
        depthFrames += (payload.count - 1024) / 3072
      }
      return (Data(), reply)
    }
    let body = #"{"segment":{"status":"in-progress"},"upload":{"parts":[{"partNumber":1,"url":"https://bucket.invalid/part"}]}}"#
    return (Data(body.utf8), reply)
  }
}

@Test func fourMinutePhotoLinksKeepDepthMovingAndAvoidUnusableSets() async throws {
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  for i in 0..<(240 * 15) {
    try Data(count: 2560).write(to: folder.appendingPathComponent(depthFrame(i).depth!.file))
  }
  for (speed, slowdown) in [(8, false), (16, false), (33, false), (100, false), (100, true)] {
    let link = ScanLink(speed, slowAfterMinute: slowdown)
    // This fixture models a serial wire by advancing time inside each PUT.
    // Keep the controller on its first lane. Parallel probes have their own test.
    let start = link.clock.now
    let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
      transport: link, phone: PhoneInstance(store: MemoryInstances()),
      policy: .init(maxBytes: (4 << 20) / 32), uplink: ScanUplink(now: { start }),
      now: { link.clock.now }, sleep: { try await link.advance($0) })
    await link.record(live)
    for _ in 0..<2000 {
      if await link.finished { break }
      // With no duty sleep a fast link can drain everything between frames.
      if await live.idle { try? await link.advance(.milliseconds(500)) }
      try await Task.sleep(for: .milliseconds(10))
    }
    let enabled = live.acceptsPhotos
    await live.stop()
    try #require(await link.finished)
    let depth = await link.depth, photos = await link.photos
    let total = photos.reduce(0, +)
    let picked = await link.picked
    let frames = await link.depthFrames
    let label = slowdown ? "100 → 8" : String(speed)
    print("\(label) Mbit/s: \(frames) depth frames, batches \(depth), photos \(photos) = \(total), picks \(picked)")
    #expect(depth.allSatisfy { $0 > 0 })
    if slowdown {
      // Only bytes already sent when capacity collapsed can be stranded.
      #expect(!enabled)
      #expect(photos[0] > 0)
      #expect(photos.dropFirst().reduce(0, +) <= 1)
    } else if speed == 8 {
      #expect(!enabled)
      #expect(await link.attempts == 0)
      #expect(picked <= 1)
    } else {
      #expect(photos.allSatisfy { $0 > 0 })
      #expect((120...200).contains(total))
      #expect(picked - total <= 2)
      // Without the former 50% idle tax, even 16 Mbit/s can deliver
      // the required set. At 33 Mbit/s the picker can run at full rate.
      if speed == 33 { #expect(total >= 190) }
      if speed == 100 {
        #expect(total >= 190)
        #expect(frames >= 3500)
      }
    }
  }
}

@Test(arguments: [nil, false, true] as [Bool?])
func depthNegotiatesLiveMoviePieces(support: Bool?) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer(videoPieces: support)
  let live = uploader(folder, server, maxBytes: 8 << 20)
  let file = try FileHandle(forWritingTo: folder.appendingPathComponent("rgb.mov"))
  try file.truncate(atOffset: 12 << 20)
  try file.close()
  await live.enqueue([])
  #expect(await live.idle)
  await live.enqueue(names)
  for _ in 0..<6000 where !(await live.idle) { try await Task.sleep(for: .milliseconds(5)) }
  await live.stop()
  let expected = support == true ? [names, ["rgb.mov.part_00000000"]] : [names]
  #expect(await server.registrations == expected)
}

@Test func growingMovieSendsOnlySafeRangesAfterFirstDepth() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer(videoPieces: true)
  let live = uploader(folder, server, maxBytes: 8 << 20)
  let url = folder.appendingPathComponent("rgb.mov")
  let file = try FileHandle(forWritingTo: url)
  defer { try? file.close() }
  try file.truncate(atOffset: (12 << 20) - 1)
  await live.enqueue(names)
  try await drain(live, until: 2)
  #expect(await live.sent == names)
  try file.truncate(atOffset: 12 << 20)
  await live.enqueue([])
  try await drain(live, until: 3)
  #expect(await live.sent == names + ["rgb.mov.part_00000000"])
  try file.seek(toOffset: 4 << 20)
  try file.write(contentsOf: Data([98, 99]))
  try file.truncate(atOffset: 16 << 20)
  for _ in 0..<10 { await live.enqueue([]) }
  try await drain(live, until: 4)
  await live.stop()
  #expect(await live.sent == names + ["rgb.mov.part_00000000", "rgb.mov.part_00000001"])
  let last = try #require(await server.uploads.last)
  #expect(last.count == (4 << 20) + 1536)
  #expect(last[512...513] == Data([98, 99]))
}

@Test func liveUploadsSharePressureWithTheRoomAndPreemptCellularMovies() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer(videoPieces: true)
  let uplink = ScanUplink()
  uplink.budget.withLock { $0.cellular = true }
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()), uplink: uplink,
    sleep: { _ in await Task.yield() })
  let file = try FileHandle(forWritingTo: folder.appendingPathComponent("rgb.mov"))
  try file.truncate(atOffset: 12 << 20)
  try file.close()
  await live.enqueue(names)
  try await drain(live, until: 2)
  #expect(await live.sent == names)
  uplink.pressure(Data(#"{"lagMs":3500}"#.utf8))
  #expect(!uplink.plan.depth)
  uplink.budget.withLock { $0.allowCellular = true }
  #expect(!uplink.plan.movie)
  await live.stop()
  #expect(await server.uploads.count == 1)
}

private actor StalledSegments: APITransport {
  var waiting = 0
  var peak = 0
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    waiting += 1
    peak = max(waiting, peak)
    defer { waiting -= 1 }
    try await Task.sleep(for: .seconds(30))
    throw URLError(.timedOut)
  }
}

@Test func stopCancelsAndJoinsEveryParallelRegistration() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 12)
  let server = StalledSegments()
  let clock = ScanClock()
  let uplink = ScanUplink(now: { clock.now })
  for lane in 1...3 {
    uplink.budget.withLock { $0.goodput(bytesPerSecond: Double(lane) * 10_000_000) }
    clock.advance(.seconds(1))
    _ = uplink.plan
  }
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(maxBytes: 3072), uplink: uplink)
  await live.enqueue(names)
  for _ in 0..<6000 where await server.waiting < 4 { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await server.peak == 4)
  await live.stop()
  await live.enqueue(names)
  #expect(await server.waiting == 0)
  #expect(await live.sent.isEmpty)
}

@Test func segmentBoundaryKeepsDepthAndConfidenceTogether() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 3)
  let server = SegmentServer()
  // Space for three individual planes but only one complete exposure.
  let live = uploader(folder, server, maxBytes: 4096)
  await live.enqueue(names)
  try await drain(live, until: names.count)
  await live.stop()
  let segments = await server.uploads
  #expect(segments.count == 3)
  for (index, payload) in segments.enumerated() {
    let url = root.appendingPathComponent("pair")
    try payload.write(to: url)
    #expect(try members(url) == Array(names.dropFirst(index * 2).prefix(2)))
  }
}

@Test func lostCompletionRetriesDepthAndMovieIndependentlyWithoutNewFrames() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 2)
  let server = SegmentServer(videoPieces: true)
  let clock = ScanClock()
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(batchDelay: .zero), now: { clock.now })
  await live.enqueue(Array(names.prefix(2)))
  try await drain(live, until: 2)
  let file = try FileHandle(forWritingTo: folder.appendingPathComponent("rgb.mov"))
  try file.truncate(atOffset: 12 << 20)
  try file.close()
  await server.loseCompletions(1)
  await live.enqueue(Array(names.suffix(2)))
  for _ in 0..<6000 where live.uplink.plan.depth { try await Task.sleep(for: .milliseconds(5)) }
  #expect(!live.uplink.plan.depth)
  live.uplink.budget.withLock { $0.cellular = true }
  clock.advance(.seconds(2))
  for _ in 0..<6000 where await live.sent.count < 4 { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await live.sent == names)
  live.uplink.budget.withLock { $0.cellular = false }
  for _ in 0..<6000 where await live.sent.count < 5 { try await Task.sleep(for: .milliseconds(5)) }
  await live.stop()
  #expect(await live.sent == names + ["rgb.mov.part_00000000"])
  #expect(await server.distinctIDs == 4)
}

@Test func dueMovieRetryUsesSpareDepthSpaceBeforeANewerRange() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 2)
  let server = SegmentServer(videoPieces: true)
  let clock = ScanClock()
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(batchDelay: .zero), now: { clock.now })
  await live.enqueue(Array(names.prefix(2)))
  try await drain(live, until: 2)
  let file = try FileHandle(forWritingTo: folder.appendingPathComponent("rgb.mov"))
  try file.truncate(atOffset: 16 << 20)
  try file.close()
  await server.loseCompletions(1)
  await live.enqueue([])
  for _ in 0..<6000 where live.uplink.plan.depth { try await Task.sleep(for: .milliseconds(5)) }
  #expect(!live.uplink.plan.depth)
  // Every lane may have fresh depth waiting as soon as it becomes available.
  await live.enqueue(Array(names.suffix(2)))
  clock.advance(.seconds(2))
  await live.enqueue([])
  try await drain(live, until: 6)
  await live.stop()
  let expected = Array(names.suffix(2)) + ["rgb.mov.part_00000000"]
  #expect(await server.registrations.dropFirst(2).first == expected)
  #expect(await live.sent == names + ["rgb.mov.part_00000000", "rgb.mov.part_00000001"])
}

@Test func liveRetryDelayGrowsToThirtySecondsAndStopClearsIt() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer()
  let clock = ScanClock()
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(batchDelay: .zero), now: { clock.now })
  await server.loseCompletions(8)
  await live.enqueue(names)
  // The shared controller also drains for two seconds after a failure.
  for (index, delay) in [2, 2, 4, 8, 16, 30, 30].enumerated() {
    for _ in 0..<6000 where live.uplink.plan.depth { try await Task.sleep(for: .milliseconds(5)) }
    try #require(!live.uplink.plan.depth)
    clock.advance(.seconds(delay) - .milliseconds(1))
    await live.enqueue([])
    #expect(await live.idle == false)
    #expect(await server.distinctIDs == index + 1)
    clock.advance(.milliseconds(1))
    await live.enqueue([])
  }
  for _ in 0..<6000 where live.uplink.plan.depth { try await Task.sleep(for: .milliseconds(5)) }
  await live.stop()
  clock.advance(.seconds(60))
  await live.enqueue(names)
  #expect(await live.idle)
  #expect(await server.distinctIDs == 8)
}

@Test func tighterBudgetLetsRegisteredMovieFinishAndDefersNextPiece() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer(videoPieces: true)
  let live = uploader(folder, server, maxBytes: 8 << 20, uplink: oneLane())
  await live.enqueue(names)
  try await drain(live, until: 2)
  await server.pause(at: .registration)
  let file = try FileHandle(forWritingTo: folder.appendingPathComponent("rgb.mov"))
  try file.truncate(atOffset: 16 << 20)
  try file.close()
  await live.enqueue([])
  for _ in 0..<6000 where !(await server.paused) { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await server.paused)
  live.uplink.budget.withLock { $0.lowPower = true }
  await live.enqueue([])
  await server.resume()
  for _ in 0..<6000 where await live.sent.count < 3 { try await Task.sleep(for: .milliseconds(5)) }
  await live.stop()
  #expect(await live.sent == names + ["rgb.mov.part_00000000"])
  #expect(await server.distinctIDs == 2)
}

@Test func pressureAndSlowProgressPreservePutUntilTenIdleSecondsThenRetry() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer()
  let clock = ScanClock()
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(batchDelay: .zero), now: { clock.now })
  await server.pause(at: .upload)
  await live.enqueue(names)
  for _ in 0..<6000 where !(await server.paused) { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await server.paused)
  clock.advance(.seconds(9))
  await server.advanceUpload()
  clock.advance(.seconds(9))
  live.uplink.budget.withLock { $0.pressure(seconds: 4) }
  await live.enqueue([])
  try await Task.sleep(for: .milliseconds(30))
  #expect(await server.paused)
  clock.advance(.seconds(1))
  for _ in 0..<6000 where await server.paused { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await server.paused == false)
  await server.resume()
  live.uplink.budget.withLock { $0.pressure(seconds: 0) }
  clock.advance(.seconds(2))
  for _ in 0..<6000 where await live.sent.isEmpty { try await Task.sleep(for: .milliseconds(5)) }
  await live.stop()
  #expect(await live.sent == names)
  #expect(await server.distinctIDs == 2)
}

@Test(arguments: [false, true])
func lostPathOrCriticalHeatCancelsThenRetriesAfterRecovery(heat: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let (folder, _, names) = try recording(root, frames: 1)
  let server = SegmentServer()
  let clock = ScanClock()
  let live = LiveSegments(bundle: folder, bundleID: UUID(), api: api, token: { "k" },
    transport: server, phone: PhoneInstance(store: MemoryInstances()),
    policy: .init(batchDelay: .zero), now: { clock.now })
  await server.pause(at: .upload)
  await live.enqueue(names)
  for _ in 0..<6000 where !(await server.paused) { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await server.paused)
  if heat { live.uplink.budget.withLock { $0.heat = .critical } }
  else { live.uplink.pathSatisfied.withLock { $0 = false } }
  for _ in 0..<6000 where await server.paused { try await Task.sleep(for: .milliseconds(5)) }
  #expect(await server.paused == false)
  await server.resume()
  clock.advance(.seconds(2))
  await live.enqueue([])
  #expect(await server.distinctIDs == 1)
  live.uplink.budget.withLock { $0.heat = .nominal }
  live.uplink.pathSatisfied.withLock { $0 = true }
  for _ in 0..<6000 where await live.sent.isEmpty { try await Task.sleep(for: .milliseconds(5)) }
  await live.stop()
  #expect(await live.sent == names)
  #expect(await server.distinctIDs == 2)
}
