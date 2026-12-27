import Capture
import Foundation
import Testing

@testable import AppSupport

private func photo(_ index: Int = 0) -> CaptureFrame {
  CaptureFrame(
    index: index, timestamp: Double(index),
    transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    intrinsics: [4, 0, 2, 0, 4, 1, 0, 0, 1], imageWidth: 4, imageHeight: 2,
    trackingState: "normal", exposure: .init(durationS: 0.001))
}

private func fixture(_ url: URL) throws -> CaptureManifest {
  let writer = try CaptureBundleWriter(directory: url, device: "Simulated")
  try writer.append(photo())
  for i in 0..<5 { try writer.appendStill(photo(i), blurPixels: 1, jpeg: Data([1])) }
  return try writer.finish(model: true, video: false)
}

private actor Builder: ModelRebuilding {
  var attempts = 0
  var running = 0
  func build(
    _ directory: URL, engine: ModelEngine,
    update: @escaping @Sendable (ModelUpdate) async -> Void
  ) async throws {
    attempts += 1
    running += 1
    defer { running -= 1 }
    #expect(running == 1)
    await update(.progress(0.4))
    await update(.skipped(2))
    if attempts == 1 { try await Task.sleep(for: .seconds(30)) }
    var data = Data([80, 75, 3, 4]) + Data(count: 44) + Data([80, 75, 5, 6]) + Data(count: 18)
    if attempts == 2 { data = Data([1]) }
    try data.write(to: ScanSidecars(capture: directory).partial)
  }
}

@MainActor private func waitForJob(_ predicate: () -> Bool) async throws {
  // A deadline, not a tolerance: a full Mac run shares the main actor with
  // video-encoding tests, and a passing wait returns as soon as the job moves.
  let deadline = ContinuousClock.now + .seconds(30)
  while !predicate() {
    guard ContinuousClock.now < deadline else { throw CaptureError.incomplete }
    await Task.yield()
  }
}

@Test @MainActor func serialReconstructionResumesAfterHeatAndRelaunch() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let first = root.appendingPathComponent("Captures/first")
  let second = root.appendingPathComponent("Captures/second")
  let builder = Builder()
  let queue = ModelQueue(renderer: builder)
  queue.enqueue(first, manifest: try fixture(first))
  queue.enqueue(second, manifest: try fixture(second))
  queue.environment(foreground: true, camera: true)
  #expect(queue.active == nil)
  queue.environment(camera: false)
  try await waitForJob { queue.jobs["first"]?.skipped == [2] }
  queue.environment(hot: true)
  try await waitForJob { queue.active == nil }
  #expect(queue.jobs["first"]?.phase == .paused)
  #expect(queue.jobs["first"]?.progress == 0.4)
  queue.cancel("second")
  let restored = ModelQueue(renderer: builder)
  await restored.restore(root: first.deletingLastPathComponent())
  #expect(restored.jobs["second"]?.phase == .cancelled)
  restored.environment(foreground: true)
  #expect(restored.active == nil && restored.awaitingResume == ["first"])
  restored.resume("first")
  try await waitForJob { restored.active == nil }
  #expect(restored.jobs["first"]?.phase == .failed)
  restored.retry("first")
  restored.retry("second")
  try await waitForJob { restored.active == nil }
  #expect(restored.jobs.values.allSatisfy { $0.phase == .ready && $0.progress == 1 })
  #expect(await builder.attempts == 4)
  #expect(try Data(contentsOf: first.appendingPathComponent("still_00000000.jpg")) == Data([1]))
  let final = ModelQueue(renderer: builder)
  await final.restore(root: first.deletingLastPathComponent())
  #expect(final.jobs["first"]?.phase == .ready)
}

@Test(arguments: [false, true]) func matchDepthByShutterAndRejectCrop(compressed: Bool) throws {
  let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: url) }
  let manifest = try fixture(url)
  #expect(manifest.engine == "triangles")
  let journal = try SessionJournal(url, device: "Simulated", model: true, video: false)
  let depthData = try compressed ? [Float(1).nextUp, 2].withUnsafeBytes {
    try DepthCodec.depth.encode($0, width: 2, height: 1, rowBytes: 8)
  } : Data([0, 60, 0, 64])
  let confidence = try compressed ? [UInt8(2), 0].withUnsafeBytes {
    try DepthCodec.confidence.encode($0, width: 2, height: 1, rowBytes: 2)
  } : Data([2, 0])
  for i in 0...1 {
    try journal.sensor(
      time: 7, rejectedJPEG: nil, width: 2, height: 1,
      depth: depthData, confidence: confidence)
    var row = photo(i)
    row.timestamp = i == 0 ? 7 : 8
    journal.record(.result(StillResult(frame: row, edgePixels: 0.5, outcome: .accepted, gained: 4)))
  }
  try journal.seal()
  let samples = try ModelSamples(url)
  #expect(samples.indices(limit: 3) == [0, 2, 4])
  #expect(samples.depth[1] == nil)
  let depth = try #require(samples.depth[0])
  let values = try #require(try depth.metres(in: url, frame: photo()))
  #expect(values[0] == (compressed ? Float(1).nextUp : 1) && values[1].isNaN)
  var frame = photo()
  frame.imageHeight = 3
  #expect(try depth.metres(in: url, frame: frame) == nil)
  #expect(ModelSamples.gravity(frame) == [0, -1, 0])
}

@Test func areaPreservesOriginalsAndIsolatesCheckpointMutations() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let url = root.appendingPathComponent("Captures/example")
  let writer = try CaptureBundleWriter(directory: url, device: "Simulated")
  let journal = try SessionJournal(
    url, device: "Simulated", model: true, video: false, engine: .area)
  for path in ["images/photo.HEIC", "images/sidecar", "checkpoints/nested/one"] {
    let output = url.appendingPathComponent("originals/" + path)
    try FileManager.default.createDirectory(
      at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data(path.utf8).write(to: output)
  }
  let index = try AreaInventory.freeze(url)
  #expect(index.members.count == 3)
  let selected = index.members.first(where: \.image)
  let image = try #require(selected)
  let local = try AreaInventory.materialize(url)
  try Data([0]).write(to: local.appendingPathComponent("checkpoints/nested/one"))
  for item in index.members {
    #expect(try Data(contentsOf: url.appendingPathComponent(item.file)) == Data(item.path.utf8))
  }
  try writer.appendArea(photo(), original: image.file, jpeg: Data([1]))
  let manifest = try journal.publish(writer, model: true, video: false)
  #expect(manifest.engine == "area" && manifest.depthFrameCount == 0)
  let archive = root.appendingPathComponent("capture.hexcap")
  try CaptureArchive.write(bundle: url, to: archive)
  #expect(try CaptureArchive.readManifest(from: archive) == manifest)
  #expect(!AreaInventory.safe("images/../one"))
  #expect(!AreaInventory.safe("/images/x"))
  #expect(!AreaInventory.safe("checkpoints/a\\b"))
  var mesh = AreaMesh()
  mesh.add(
    frame: photo(), width: 4, height: 2, values: Array(repeating: 2, count: 8), confidence: nil)
  #expect(mesh.mesh.faces.count == 6)
  #expect(mesh.mesh.vertices[0].z == -2)
  try FileManager.default.removeItem(at: local.appendingPathComponent("images/photo.HEIC"))
  #expect(throws: (any Error).self) { try AreaInventory.materialize(url) }
  #expect(try Data(contentsOf: url.appendingPathComponent(image.file)) == Data(image.path.utf8))
}

@Test func engineMigrationAndPersistence() {
  let id = UUID().uuidString
  let defaults = UserDefaults(suiteName: id)!
  defer { defaults.removePersistentDomain(forName: id) }
  #expect(ModelEngine.selected(in: defaults) == .triangles)
  defaults.set("area", forKey: ModelEngine.key)
  #expect(ModelEngine.selected(in: defaults) == .area)
}

@Test func depthProjectionUsesBothPosesAndRejectsStaleOrUncalibratedPixels() throws {
  let source = photo()
  var target = photo()
  target.transform[3] = 0.25
  let input = ModelSamples.Map(width: 4, height: 2, values: [1, 1, 1, 2, .nan, 1, 1, 1])
  let output = try #require(ModelSamples.project(input, from: source, to: target))
  #expect(output.values[0] == 1)
  #expect(output.values[2].isNaN)
  #expect(output.values[3] == 2)
  #expect(output.values[7].isNaN)
  target.timestamp = 1
  #expect(ModelSamples.project(input, from: source, to: target) == nil)
  target.timestamp = 0
  var cropped = source
  cropped.imageWidth = 3
  #expect(ModelSamples.project(input, from: cropped, to: target) == nil)
}

@Test @MainActor func areaWithoutCalibrationCanRebuildLocallyButHasNoUploadManifest() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/area")
  let writer = try CaptureBundleWriter(directory: directory, device: "Simulated")
  let folder = writer.directory.appendingPathComponent("originals/images")
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  try Data([1]).write(to: folder.appendingPathComponent("IMG_1.HEIC"))
  let queue = ModelQueue(renderer: Builder())
  let capture = LocalCapture(directory: directory, upload: nil)
  queue.enqueueFrozen(capture)
  #expect(queue.jobs.isEmpty)
  _ = try AreaInventory.freeze(directory)
  #expect(capture.interrupted && capture.isModel)
  #expect(ModelQueue.manifest(directory) == nil)
  queue.enqueueFrozen(capture)
  #expect(queue.jobs[capture.id]?.engine == .area)
  let restored = ModelQueue(renderer: Builder())
  await restored.restore(root: directory.deletingLastPathComponent())
  #expect(restored.jobs[capture.id]?.phase == .paused)
}

@Test func preparingArchiveReusesPublishedBytesAndRecoversTruncation() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let bundle = root.appendingPathComponent("Captures/a")
  let archive = root.appendingPathComponent("capture.hexcap")
  let manifest = try fixture(bundle)
  try PreparedArchive.ensure(bundle: bundle, archive: archive)
  let expected = try Data(contentsOf: archive)
  let stamp = Date(timeIntervalSince1970: 100)
  try FileManager.default.setAttributes([.modificationDate: stamp], ofItemAtPath: archive.path)
  try PreparedArchive.ensure(bundle: bundle, archive: archive)
  let values = try archive.resourceValues(forKeys: [.contentModificationDateKey])
  #expect(values.contentModificationDate == stamp)
  try expected.dropLast(20).write(to: archive)
  try PreparedArchive.ensure(bundle: bundle, archive: archive)
  #expect(try Data(contentsOf: archive) == expected)
  #expect(try CaptureArchive.readManifest(from: archive) == manifest)
}

@Test @MainActor func danglingReconstructionIsRedEvenWithoutCaptureJournal() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/old")
  let builder = Builder()
  let original = ModelQueue(renderer: builder)
  original.enqueue(directory, manifest: try fixture(directory))
  let log = directory.appendingPathComponent("lifecycle.jsonl")
  let started = #"{"version":1,"uptime":1,"event":{"reconstruction":{"stage":"reconstruction-started"}}}"#
  try Data((started + "\n" + #"{"version":"#).utf8).write(to: log)
  let restored = ModelQueue(renderer: builder)
  await restored.restore(root: directory.deletingLastPathComponent())
  restored.environment(foreground: true)
  #expect(restored.jobs["old"]?.phase == .failed)
  #expect(restored.jobs["old"]?.error == "rebuild crashed")
  #expect(restored.awaitingResume.isEmpty)
  #expect(restored.active == nil)
  #expect(await builder.attempts == 0)
}

@Test func heicFolderPublishesSeriallyAndReusesOnlyFinishedImages() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/scan")
  let original = try fixture(directory)
  let samples = try ModelSamples(directory)
  let indices = samples.indices(limit: 3)
  var order: [Int] = []
  weak var previous: NSObject?
  func encode(_ index: Int, _ target: URL) throws {
    #expect(previous == nil)
    let image = NSObject()
    previous = image
    defer { withExtendedLifetime(image) {} }
    #expect(!FileManager.default.fileExists(atPath: target.path))
    order.append(index)
    try Data([UInt8(index)]).write(to: target)
    if order.count == 2 { throw CaptureError.recordingFailed }
  }
  #expect(throws: CaptureError.recordingFailed) {
    try samples.writeFolder(indices: indices, encode: encode)
  }
  let folder = try samples.writeFolder(indices: indices, encode: encode)
  #expect(try samples.writeFolder(indices: indices, encode: encode) == folder)
  #expect(order == [0, 2, 2, 4])
  #expect(previous == nil)
  #expect(try FileManager.default.contentsOfDirectory(atPath: folder.path).sorted() ==
    ["00000000.heic", "00000002.heic", "00000004.heic"])
  #expect(try ScanMetadata.manifest(directory) == original)
  for still in samples.stills {
    #expect(try Data(contentsOf: directory.appendingPathComponent(still.file)) == Data([1]))
  }
}

private struct FailingBuild: ModelRebuilding {
  func build(_ directory: URL, engine: ModelEngine,
    update: @escaping @Sendable (ModelUpdate) async -> Void) async throws {
    #expect(SessionJournal.reconstructionInterrupted(in: directory))
    throw CaptureError.invalidFrame
  }
}

@Test @MainActor func cameraReleaseAndResourcesGateEveryAttempt() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/gated")
  var memory = PhoneModel.minimumHeadroom
  let queue = ModelQueue(renderer: FailingBuild()) {
    try PhoneModel.require(available: memory, hot: false)
  }
  #expect(throws: PhoneModel.Pause.self) {
    try PhoneModel.require(available: Int.max, hot: true)
  }
  var camera: NSObject? = NSObject()
  var mesh: NSObject? = NSObject()
  queue.trackCamera(try #require(camera))
  queue.trackCamera(try #require(mesh))
  queue.environment(foreground: true, hot: true)
  queue.enqueue(directory, manifest: try fixture(directory))
  #expect(queue.jobs["gated"]?.phase == .paused)
  camera = nil
  queue.environment(hot: false, camera: false)
  #expect(queue.active == nil && queue.awaitingResume.isEmpty)
  mesh = nil
  try await waitForJob { queue.awaitingResume.contains("gated") }
  #expect(queue.jobs["gated"]?.phase == .paused)
  #expect(!FileManager.default.fileExists(atPath: directory.appendingPathComponent("lifecycle.jsonl").path))
  memory += 1
  queue.resume("gated")
  try await waitForJob { queue.active == nil }
  #expect(queue.jobs["gated"]?.error == "invalidFrame")
  #expect(!SessionJournal.reconstructionInterrupted(in: directory))
  let log = try String(contentsOf: directory.appendingPathComponent("lifecycle.jsonl"), encoding: .utf8)
  #expect(log.contains("reconstruction-ended") && log.contains("failed"))
  let restored = ModelQueue(renderer: FailingBuild())
  await restored.restore(root: directory.deletingLastPathComponent())
  #expect(restored.jobs["gated"]?.error == "invalidFrame")
}

@Test @MainActor func phoneModelPreferenceStopsRunningAndBlocksNewAndRestoredWork() async throws {
  let name = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: name))
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(name)
  defer {
    defaults.removePersistentDomain(forName: name)
    try? FileManager.default.removeItem(at: root)
  }
  let directory = root.appendingPathComponent("Captures/first")
  let other = root.appendingPathComponent("Captures/second")
  let builder = Builder()
  let queue = ModelQueue(renderer: builder, defaults: defaults)
  #expect(queue.enabled)
  queue.environment(foreground: true)
  queue.enqueue(directory, manifest: try fixture(directory))
  try await waitForJob { queue.jobs["first"]?.progress == 0.4 }
  queue.setEnabled(false)
  try await waitForJob { queue.active == nil }
  #expect(queue.jobs["first"]?.phase == .paused)
  #expect(!SessionJournal.reconstructionInterrupted(in: directory))
  let restored = ModelQueue(renderer: builder, defaults: defaults)
  #expect(!restored.enabled)
  let manifest = try fixture(other)
  await restored.restore(root: directory.deletingLastPathComponent())
  restored.environment(foreground: true)
  restored.resume("first")
  restored.enqueue(other, manifest: manifest)
  #expect(restored.jobs["second"] == nil)
  #expect(restored.awaitingResume == ["first"])
  #expect(restored.active == nil)
  #expect(await builder.attempts == 1)
  restored.setEnabled(true)
  #expect(PhoneModel.enabled(in: defaults))
  #expect(restored.active == nil)
}

@Test @MainActor func unavailableBreadcrumbPreventsRendererStart() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/scan")
  let manifest = try fixture(directory)
  try FileManager.default.createDirectory(at: directory.appendingPathComponent("lifecycle.jsonl"),
    withIntermediateDirectories: false)
  let builder = Builder()
  let queue = ModelQueue(renderer: builder)
  queue.environment(foreground: true)
  queue.enqueue(directory, manifest: manifest)
  try await waitForJob { queue.active == nil }
  #expect(queue.jobs["scan"]?.phase == .failed)
  #expect(queue.jobs["scan"]?.error != nil)
  #expect(await builder.attempts == 0)
}

@Test func journalOutcomeSurvivesUploadsAndOnlyCommittedLinesCount() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("Captures/old")
  _ = try fixture(directory)
  let journal = try SessionJournal(directory, device: "Simulated", model: true, video: false)
  try journal.seal()
  let sealed = directory.appendingPathComponent("session.jsonl")
  let bytes = try Data(contentsOf: sealed)
  try SessionJournal.reconstruction(in: directory)
  SessionJournal.note(.upload("started"), in: directory)
  let tail = directory.appendingPathComponent("lifecycle.jsonl")
  var data = try Data(contentsOf: tail)
  data.append(try SessionRecord.line(.reconstruction(stage: "reconstruction-ended", outcome: "ready"), elapsed: 0).dropLast())
  try data.write(to: tail)
  #expect(SessionJournal.reconstructionInterrupted(in: directory))
  // A second attempt repairs the torn suffix and supersedes the crashed attempt.
  try SessionJournal.reconstruction(in: directory)
  try SessionJournal.reconstruction(in: directory, outcome: "cancelled")
  SessionJournal.note(.upload("done"), in: directory)
  #expect(!SessionJournal.reconstructionInterrupted(in: directory))
  #expect(try Data(contentsOf: sealed) == bytes)
  let rows = try Data(contentsOf: tail).split(separator: 10)
  #expect(rows.count == 5)
  for line in rows { _ = try JSONDecoder().decode(SessionRecord.self, from: line) }
}

@Test func depthAspectAndCameraGravityUseNativeSensorAxes() throws {
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: directory) }
  try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
  let bytes = Data(Array(repeating: [UInt8(0), 60], count: 256 * 192).flatMap { $0 })
  try bytes.write(to: directory.appendingPathComponent("shutters.bin"))
  let depth = ModelSamples.Depth(width: 256, height: 192,
    values: SessionSpan(offset: 0, bytes: bytes.count), confidence: nil)
  var frame = photo()
  frame.imageWidth = 4032
  frame.imageHeight = 3024
  frame.transform = [0,-1,0,0, 1,0,0,0, 0,0,1,0, 0,0,0,1]
  #expect(ModelSamples.gravity(frame) == [-1,0,0])
  #expect(try depth.metres(in: directory, frame: frame)?.count == 256 * 192)
  frame.imageHeight = 2268
  #expect(try depth.metres(in: directory, frame: frame) == nil)
}

@Test @MainActor func memoryWarningDrainsActiveWithoutAdvancingPendingWork() async throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let first = root.appendingPathComponent("Captures/first")
  let next = root.appendingPathComponent("Captures/next")
  let builder = Builder()
  let queue = ModelQueue(renderer: builder)
  queue.environment(foreground: true)
  queue.enqueue(first, manifest: try fixture(first))
  queue.enqueue(next, manifest: try fixture(next))
  try await waitForJob { queue.jobs["first"]?.progress == 0.4 }
  queue.pauseAll()
  try await waitForJob { queue.active == nil }
  queue.environment(foreground: true, hot: false)
  #expect(queue.enabled && queue.awaitingResume == ["first", "next"])
  #expect(queue.jobs.values.allSatisfy { $0.phase == .paused })
  #expect(await builder.attempts == 1)
  #expect(!SessionJournal.reconstructionInterrupted(in: first))
}
