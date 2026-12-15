import Capture
import Foundation
import Testing

@testable import Upload

@Test @MainActor func backgroundSessionCompletionRunsOnMainActorOnce() async throws {
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  let archive = folder.appendingPathComponent("source.hexcap")
  try Data([1]).write(to: archive)
  let uploader = try BundleUploader(
    directory: folder.appendingPathComponent("transfer"), archive: archive,
    placement: .explicit(try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)),
    apiBase: URL(string: "https://api.example.test/api/v1")!, token: { "unused" })
  var completions = 0
  await uploader.onBackgroundEventsFinished { @MainActor in
    MainActor.preconditionIsolated()
    completions += 1
  }
  await uploader.drained()
  await uploader.drained()
  #expect(completions == 1)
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
  let uploader = try BundleUploader(
    directory: folder, archive: archive,
    placement: .explicit(try BundlePlacement(latitude: 37, longitude: -122, uncertaintyM: 12)),
    apiBase: base, token: { "unused" })
  let before = await uploader.snapshot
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
