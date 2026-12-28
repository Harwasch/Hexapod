import Capture
import Foundation
import Testing

@testable import Upload

func makeUploadArchive(root: URL, model: Bool, payloadBytes: Int) throws -> URL {
  let bundle = root.appendingPathComponent("bundle")
  let writer = try CaptureBundleWriter(directory: bundle, device: "fixture")
  let frame = CaptureFrame(
    index: 0, timestamp: 0, transform: Array(repeating: 0, count: 16),
    intrinsics: Array(repeating: 0, count: 9), imageWidth: 4032, imageHeight: 3024,
    trackingState: "normal", exposure: .init(durationS: 0.002))
  try writer.append(frame)
  let payload = Data(count: payloadBytes)
  if model {
    try writer.appendStill(frame, blurPixels: 0.5, jpeg: payload)
  } else {
    try payload.write(to: bundle.appendingPathComponent("rgb.mov"))
  }
  _ = try writer.finish(model: model, video: !model)
  let directory = root.appendingPathComponent("transfer")
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  let archive = directory.appendingPathComponent("capture.hexcap")
  try CaptureArchive.write(bundle: bundle, to: archive)
  return archive
}

@Test(arguments: [false, true]) @MainActor
func backgroundSessionCompletionRunsOnMainActorOnce(corrupt: Bool) async throws {
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  let archive = try makeUploadArchive(root: folder, model: true, payloadBytes: 1)
  if corrupt { try Data([1]).write(to: archive) }
  let uploader = try BundleUploader(
    directory: folder.appendingPathComponent("transfer"), archive: archive,
    placement: .explicit(try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)),
    apiBase: URL(string: "https://api.example.test/api/v1")!, token: { "" })
  var completions = 0
  await uploader.onBackgroundEventsFinished { @MainActor in
    MainActor.preconditionIsolated()
    completions += 1
  }
  var second = 0
  await uploader.onBackgroundEventsFinished { @MainActor in
    MainActor.preconditionIsolated()
    second += 1
  }
  await uploader.drained()
  await uploader.drained()
  #expect(completions == 1 && second == 1)
  let state = await uploader.snapshot
  #expect(state.transferLabel == (corrupt ? "Failed · Upload failed" : "Paused · 0%"))
}

@Test func chunkBoundaries() throws {
  let size: UInt64 = 8 * 1024 * 1024
  for total in [UInt64(1), size, size + 1, size * 3] {
    let plan = try ChunkPlan(totalBytes: total, partSize: size)
    let chunks = try (1...plan.count).map { try plan.chunk($0) }
    #expect(chunks.reduce(UInt64(0)) { $0 + $1.bytes } == total)
    #expect(chunks.last!.offset + chunks.last!.bytes == total)
    #expect(chunks.first!.offset == 0)
  }
  #expect(throws: UploadError.self) { try ChunkPlan(totalBytes: 0, partSize: size) }
  #expect(throws: UploadError.self) { try ChunkPlan(totalBytes: size, partSize: 1) }
  #expect(throws: UploadError.self) { try ChunkPlan(totalBytes: UInt64.max, partSize: size) }
}

@Test func restartAndAcknowledgement() throws {
  let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: url) }
  var state = try UploadState(name: "Fixture", totalBytes: 16 * 1024 * 1024 + 1)
  state.partSize = 8 * 1024 * 1024
  try state.acknowledge(part: 2, etag: "two")
  try state.save(to: url)
  state = try UploadState.load(from: url)
  #expect(try state.nextPart() == 1)
  try state.acknowledge(part: 1, etag: "lost-response-retry")
  try state.acknowledge(part: 1, etag: "replacement")
  #expect(state.completed.count == 2)
  #expect(try state.nextPart() == 3)
  try state.acknowledge(part: 3, etag: "last")
  #expect(try state.nextPart() == nil)
  #expect(throws: UploadError.self) { try state.acknowledge(part: 4, etag: "bad") }
  #expect(throws: UploadError.self) { try state.acknowledge(part: 3, etag: "") }
}

@Test func chunkBodyContainsOnlyRequestedBytes() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: root) }
  let archive = root.appendingPathComponent("archive")
  let part = root.appendingPathComponent("part")
  try Data([0, 1, 2, 3, 4, 5]).write(to: archive)
  try BundleUploader.materialize(
    UploadChunk(partNumber: 1, offset: 2, bytes: 3), archive: archive, destination: part)
  #expect(try Data(contentsOf: part) == Data([2, 3, 4]))
  #expect(throws: UploadError.self) {
    try BundleUploader.materialize(
      UploadChunk(partNumber: 2, offset: 5, bytes: 2), archive: archive, destination: part)
  }
}

@Test func relaunchRestoresIdentityAndRejectsDifferentServer() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: root) }
  let archive = root.appendingPathComponent("source.hexcap")
  try Data([1, 2, 3]).write(to: archive)
  let folder = root.appendingPathComponent("transfer")
  let base = URL(string: "https://api.example.test/api/v1")!
  let scanID = UUID()
  let uploader = try BundleUploader(
    directory: folder, archive: archive, scanID: scanID,
    placement: .explicit(try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)),
    apiBase: base, token: { "unused" })
  let before = await uploader.snapshot
  #expect(before.bundleID == scanID)
  let resumed = try BundleUploader(directory: folder, apiBase: base, token: { "unused" })
  #expect(await resumed.snapshot == before)
  #expect(throws: UploadError.self) {
    try BundleUploader(
      directory: folder, apiBase: URL(string: "https://other.example.test/api/v1")!,
      token: { "unused" })
  }
  #expect(try Data(contentsOf: folder.appendingPathComponent("capture.hexcap")) == Data([1, 2, 3]))
}

@Test func placementRejectsInventedCoordinates() throws {
  #expect(throws: UploadError.self) {
    try BundlePlacement(latitude: 91, longitude: 0, uncertaintyM: 5)
  }
  #expect(throws: UploadError.self) {
    try BundlePlacement(latitude: 0, longitude: .nan, uncertaintyM: 5)
  }
  let placement = try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)
  #expect(placement.lat == 37 && placement.lon == -122)
}

@Test func archiveAlreadyInTransferDirectoryIsPreserved() throws {
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  let archive = folder.appendingPathComponent("capture.hexcap")
  try Data([9, 8, 7]).write(to: archive)
  _ = try BundleUploader(
    directory: folder, archive: archive,
    placement: .explicit(try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)),
    apiBase: URL(string: "https://api.example.test/api/v1")!, token: { "unused" })
  #expect(try Data(contentsOf: archive) == Data([9, 8, 7]))
}

@Test func uploadDefaultsToBundleGPSAndKeepsOptionalSite() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let folder = root.appendingPathComponent("bundle")
  let writer = try CaptureBundleWriter(directory: folder, device: "fixture")
  try Data([1]).write(to: folder.appendingPathComponent("rgb.mov"))
  try writer.append(
    CaptureFrame(
      index: 0, timestamp: 0, transform: Array(repeating: 0, count: 16),
      intrinsics: Array(repeating: 0, count: 9), imageWidth: 1, imageHeight: 1,
      trackingState: "normal"))
  let fix = CaptureLocation(
    timestamp: 1_800_000_000, latitude: 37, longitude: -122, altitudeM: 100,
    horizontalAccuracyM: 12, verticalAccuracyM: 20)
  try writer.appendLocation(fix)
  _ = try writer.finish()
  let archive = root.appendingPathComponent("source.hexcap")
  try CaptureArchive.write(bundle: folder, to: archive)
  let base = URL(string: "https://api.example.test/api/v1")!
  for site in [nil, UUID()] {
    let uploader = try BundleUploader(
      directory: root.appendingPathComponent(UUID().uuidString), archive: archive,
      siteID: site, apiBase: base, token: { "unused" })
    let state = await uploader.snapshot
    #expect(
      state.placement == (try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)))
    #expect(state.siteID == site)
    let payload =
      try JSONSerialization.jsonObject(
        with: JSONEncoder().encode(
          Begin(name: state.name, siteId: state.siteID, placement: state.placement)))
      as! [String: Any]
    let metadata = payload["metadata"] as! [String: Double]
    #expect(metadata["lat"] == 37 && metadata["lon"] == -122)
    #expect(metadata["locationAccuracyM"] == 12)
    #expect((payload["siteId"] as? String) == site?.uuidString)
  }
}

@Test func missingGPSRequiresSiteOrExplicitPlacement() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let writer = try CaptureBundleWriter(directory: root, device: "fixture")
  try Data([1]).write(to: root.appendingPathComponent("rgb.mov"))
  try writer.append(
    CaptureFrame(
      index: 0, timestamp: 0, transform: Array(repeating: 0, count: 16),
      intrinsics: Array(repeating: 0, count: 9), imageWidth: 1, imageHeight: 1,
      trackingState: "normal"))
  _ = try writer.finish()
  let archive = root.deletingLastPathComponent().appendingPathComponent(
    UUID().uuidString + ".hexcap")
  defer { try? FileManager.default.removeItem(at: archive) }
  try CaptureArchive.write(bundle: root, to: archive)
  #expect(throws: UploadError.self) {
    try BundlePlacementSource.bundleGPS.resolve(archive: archive, siteID: nil)
  }
  let site = UUID()
  let uploader = try BundleUploader(
    directory: root.appendingPathComponent("transfer"), archive: archive, siteID: site,
    apiBase: URL(string: "https://api.example.test/api/v1")!, token: { "unused" })
  let state = await uploader.snapshot
  #expect(state.placement == nil && state.siteID == site)
  let payload =
    try JSONSerialization.jsonObject(
      with: JSONEncoder().encode(
        Begin(name: state.name, siteId: site, placement: state.placement))) as! [String: Any]
  #expect((payload["metadata"] as? [String: Double]) == [:])
  #expect((payload["siteId"] as? String) == site.uuidString)
}

@Test func modelStartAnnouncesAnIntegerVersionWithoutReplacingPlacement() throws {
  let begin = Begin(name: "scan", siteId: nil,
    placement: try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12), version: 2)
  let data = try JSONEncoder().encode(begin)
  let body = String(decoding: data, as: UTF8.self)
  #expect(body.contains(#""bundleVersion":2"#))
  #expect(!body.contains(#""bundleVersion":2."#))
  #expect(begin.metadata["lat"] == 37)
}

@Test func windowStartsAtFirstHoleAndSkipsAcknowledgedPartsWithinTheRange() throws {
  let size: UInt64 = 8 * 1024 * 1024
  var state = try UploadState(name: "Field", totalBytes: 69 * size + 1)
  state.partSize = size
  #expect(try state.nextWindow() == Array(1...8))
  for number in 1...32 where number != 7 {
    try state.acknowledge(part: number, etag: "ok")
  }
  #expect(try state.nextWindow() == [7] + Array(33...38))
  try state.acknowledge(part: 7, etag: "retried")
  #expect(try state.nextWindow() == Array(33...40))
  for number in 33...69 { try state.acknowledge(part: number, etag: "ok") }
  #expect(try state.nextWindow() == [70])
  try state.acknowledge(part: 70, etag: "last")
  #expect(try state.nextWindow().isEmpty)
}

@Test func legacyRetryRestoresAsPausedWithTheOriginalAcknowledgements() throws {
  let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: url) }
  let json = """
    {"version":1,"bundleID":"E54ED032-BE71-4975-B46C-8B03962CBC5A","name":"Field",
     "totalBytes":16777216,"partSize":8388608,"captureID":"capture","fileID":"file",
     "completed":[{"partNumber":1,"etag":"one"}],"lastError":"Upload needs retry"}
    """
  try Data(json.utf8).write(to: url)
  let state = try UploadState.load(from: url)
  #expect(state.paused == true)
  #expect(state.lastError == nil)
  #expect(state.transferLabel == "Paused · 50%")
  #expect(state.progressLabel == "50%")
  #expect(try state.nextWindow() == [2])
}

@Test func pausesAndFailuresUseAcknowledgedBytesAndClearOnProgress() throws {
  var state = try UploadState(name: "Field", totalBytes: 10 * 1024 * 1024)
  state.partSize = 8 * 1024 * 1024
  try state.acknowledge(part: 2, etag: "short")
  let transient: [any Error] = [
    URLError(.timedOut), URLError(.cancelled), URLError(.networkConnectionLost),
    CancellationError(), UploadError.missingCredentials, UploadError.http(0),
    UploadError.http(408), UploadError.http(429), UploadError.http(500), UploadError.http(503),
  ]
  for error in transient {
    state.record(error)
    #expect(state.lastError == nil)
    #expect(state.transferLabel == "Paused · 20%")
  }
  for error in [UploadError.changedArchive, .invalidPlan, .invalidState, .http(400), .http(403), .http(409)] {
    state.record(error)
    #expect(state.paused != true)
    #expect(state.transferLabel == "Failed · Upload failed")
  }
  try state.acknowledge(part: 1, etag: "first")
  #expect(state.transferLabel == "Uploading 100%")
}

@Test func aPausedUploadRemembersWhyAcrossARelaunch() throws {
  let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: url) }
  let full = NSError(domain: NSPOSIXErrorDomain, code: Int(ENOSPC))
  let wrapped = NSError(domain: NSCocoaErrorDomain, code: 512, userInfo: [NSUnderlyingErrorKey: full])
  let reasons: [(any Error, UploadPause)] = [
    (URLError(.timedOut), .network), (UploadError.http(503), .server), (UploadError.http(0), .interrupted),
    (UploadError.missingETag, .interrupted), (full, .phoneFull), (wrapped, .phoneFull),
    (CocoaError(.fileWriteOutOfSpace), .phoneFull), (UploadError.missingCredentials, .signIn),
    (UploadError.http(401), .signIn), (CancellationError(), .unknown),
  ]
  var state = try UploadState(name: "Field", totalBytes: 10)
  for (error, reason) in reasons {
    state.record(error)
    try state.save(to: url)
    #expect(try UploadState.load(from: url).pauseReason == reason)
  }
  let saved = try String(contentsOf: url, encoding: .utf8)
  try saved.replacingOccurrences(of: "unknown", with: "later").write(to: url, atomically: true, encoding: .utf8)
  let later = try UploadState.load(from: url)
  #expect(later.paused == true && later.pauseReason == nil)
  state.record(UploadError.changedArchive)
  #expect(state.pauseReason == nil)
  state.record(URLError(.timedOut))
  state.clearInterruption()
  #expect(state.pauseReason == nil)
}

@Test func modelProgressRoundsAcknowledgementsAcrossRelaunch() throws {
  let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: url) }
  var state = try UploadState(name: "Model", totalBytes: 1_045_093_376)
  state.partSize = 8 * 1024 * 1024
  for part in 1...17 { try state.acknowledge(part: part, etag: "etag") }
  state.record(URLError(.networkConnectionLost))
  try state.save(to: url)
  let restored = try UploadState.load(from: url)
  #expect(restored.transferLabel == "Paused · 14%")
  #expect(try restored.nextPart() == 18)
}

@Test func legacySigningCountersCannotSubstituteForETags() throws {
  let json = """
    {"version":1,"bundleID":"E54ED032-BE71-4975-B46C-8B03962CBC5A","name":"Field",
     "totalBytes":83886080,"partSize":8388608,"serverProgress":0.99,"partsCompleted":9,
     "partsTotal":10,"completed":[{"partNumber":2,"etag":"ok"}]}
    """
  let restored = try JSONDecoder().decode(UploadState.self, from: Data(json.utf8))
  #expect(restored.progressLabel == "10%")
  #expect(restored.confirmedBytes == 8 << 20)
  #expect(try restored.nextPart() == 1)
}

@Test(arguments: [false, true])
func virtualPartsMatchCaptureArchiveAcrossRelaunch(model: Bool) async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let original = try makeUploadArchive(root: root, model: model, payloadBytes: 7013)
  let bundle = root.appendingPathComponent("bundle")
  let directory = root.appendingPathComponent("new")
  let base = URL(string: "https://api.example.test/api/v1")!
  let uploader = try BundleUploader(directory: directory, bundle: bundle, siteID: UUID(),
    apiBase: base, token: { "unused" })
  let restored = try BundleUploader(directory: directory, bundle: bundle, apiBase: base, token: { "unused" })
  #expect(await restored.snapshot == uploader.snapshot)
  #expect(!FileManager.default.fileExists(atPath: directory.appendingPathComponent("capture.hexcap").path))
  let source = try VirtualArchive(bundle: bundle, directory: directory)
  let body = directory.appendingPathComponent("part.body")
  var bytes = Data()
  // Non-aligned splits cut headers, manifest, payloads, padding and end blocks.
  for offset in stride(from: UInt64(0), to: source.totalBytes, by: 413) {
    try source.materialize(UploadChunk(partNumber: 1, offset: offset, bytes: min(413, source.totalBytes - offset)),
      destination: body)
    bytes.append(try Data(contentsOf: body))
  }
  #expect(bytes == (try Data(contentsOf: original)))
  if !model {
    let movie = bundle.appendingPathComponent("rgb.mov")
    let shortened = try VirtualArchive(bundle: bundle, directory: directory,
      omitting: ["rgb.mov": String(repeating: "a", count: 64)])
    try Data(repeating: 7, count: 7013).write(to: movie, options: .atomic)
    #expect(throws: UploadError.self) {
      try source.materialize(UploadChunk(partNumber: 1, offset: 0, bytes: source.totalBytes), destination: body)
    }
    try shortened.materialize(UploadChunk(partNumber: 1, offset: 0, bytes: shortened.totalBytes), destination: body)
    #expect(shortened.totalBytes < source.totalBytes)
    #expect(try CaptureArchive.readManifest(from: body) == shortened.manifest)
  }
}

@Test func meterSmoothsParallelAcknowledgementsAndLogsRetriesAndCompletion() throws {
  let start = Date(timeIntervalSince1970: 100)
  var state = try UploadState(name: "Room", totalBytes: 32 << 20)
  state.partSize = 8 << 20
  state.starting([1, 2, 3, 4], now: start)
  state.starting([2], now: start + 1)
  try state.acknowledge(part: 2, etag: "ok", now: start + 4)
  try state.acknowledge(part: 1, etag: "ok", now: start + 4)
  var meter = try #require(state.meter)
  #expect(meter.rate(now: start + 4) == Double(4 << 20))
  meter.confirmed(8 << 20, now: start + 12)
  let rate = try #require(meter.rate(now: start + 12))
  #expect(rate > Double(1 << 20) && rate < Double(4 << 20))
  #expect(meter.rate(now: start + 73) == nil)
  #expect(meter.log(now: start + 59, confirmed: 0, parts: 0, complete: false) == nil)
  #expect(meter.log(now: start + 60, confirmed: 60_000_000, parts: 3, complete: false)
    == "bytes=60000000 seconds=60.0 MB/s=1.00 parts=3 retries=1")
  #expect(meter.log(now: start + 61, confirmed: 61_000_000, parts: 4, complete: true) != nil)
}

@Test func virtualMoviePiecesResumeFromOriginalOffsets() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let size = 4 << 20
  let original = try makeUploadArchive(root: root, model: false, payloadBytes: 2 * size + 3)
  let directory = original.deletingLastPathComponent()
  let folder = root.appendingPathComponent("bundle")
  let movie = folder.appendingPathComponent("rgb.mov")
  let tail = Data([11, 22, 33])
  try (Data(count: size * 2) + tail).write(to: movie)
  let omit = ["rgb.mov.part_00000001": String(repeating: "a", count: 64)]
  let digest = String(repeating: "b", count: 64)
  let initial = try VirtualArchive(bundle: folder, directory: directory, omitting: omit, movieSHA256: digest)
  let restored = try VirtualArchive(bundle: folder, directory: directory)
  #expect(restored.totalBytes == initial.totalBytes)
  let body = directory.appendingPathComponent("body")
  try restored.materialize(UploadChunk(partNumber: 1, offset: 0, bytes: restored.totalBytes), destination: body)
  let archive = directory.appendingPathComponent("pieces")
  try CaptureArchive.write(bundle: folder, to: archive, omitting: omit, movieSHA256: digest)
  for url in [archive, body] {
    let bytes = try Data(contentsOf: url)
    #expect(bytes.count < size + 16384)
    #expect(bytes.range(of: Data("rgb.mov.part_00000000".utf8)) != nil)
    #expect(bytes.range(of: Data("rgb.mov.part_00000001".utf8)) == nil)
    let range = try #require(bytes.range(of: Data("rgb.mov.part_00000002".utf8)))
    #expect(bytes.dropFirst(range.lowerBound + 512).prefix(3) == tail)
    #expect(try CaptureArchive.readManifest(from: url).files.first { $0.path == "rgb.mov" }?.sha256 == digest)
  }
  try Data(count: 2 * size + 3).write(to: movie, options: .atomic)
  #expect(throws: UploadError.self) {
    try restored.materialize(UploadChunk(partNumber: 1, offset: 0, bytes: restored.totalBytes), destination: body)
  }
}
