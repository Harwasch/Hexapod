import Capture
import Foundation
import Networking
import Upload
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif
import Testing
@testable import AppSupport

private struct Recording {
  let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  let id = UUID().uuidString
  var root: URL { base.appendingPathComponent("Captures") }
  var folder: URL { root.appendingPathComponent(id) }
  var shelf: URL { base.appendingPathComponent("Quarantine/Captures/" + id) }
  let start = Date(timeIntervalSince1970: 1_700_000_000)

  func make(quarantined: Bool = false, model: Bool = false) throws {
    let folder = quarantined ? shelf : self.folder
    let writer = try CaptureBundleWriter(directory: folder, device: "Recorder")
    try Data([1]).write(to: folder.appendingPathComponent("rgb.mov"))
    for index in 0...3 {
      let depth = DepthReference(file: "d\(index).f16", confidence: "d\(index).u8", width: 1, height: 1)
      try Data([0, 1]).write(to: folder.appendingPathComponent(depth.file))
      try Data([2]).write(to: folder.appendingPathComponent(depth.confidence))
      try writer.append(CaptureFrame(index: index, timestamp: Double(index),
        transform: [1,0,0,Double(index), 0,1,0,0, 0,0,1,0, 0,0,0,1],
        intrinsics: [100,0,50, 0,100,40, 0,0,1], imageWidth: 100, imageHeight: 80,
        trackingState: "normal", depth: depth))
    }
    try SessionRecord.line(.start(device: "Recorder", model: model, video: true, date: start), elapsed: 0)
      .write(to: folder.appendingPathComponent("session.jsonl"))
    try Data().write(to: folder.appendingPathComponent("session.bin"))
    SessionJournal.note(.error(stage: "finish", code: "sampleCount"), in: folder)
  }
}

@Test func unfinishedMovieWaitsForRepairWithoutIsolation() throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let row = try #require(CaptureInventory.list(at: scan.root, forPlaces: true).map(CaptureRow.init).first)
  #expect(row.video.lastPathComponent == "rgb.mov")
  #expect(row.details?.duration == 3)
  #expect(BuildState(capture: row, job: nil) == .saving)
  _ = try CaptureInventory.list(at: scan.root)
  #expect(FileManager.default.fileExists(atPath: scan.folder.path))
}

private actor Samples: MovieSamples {
  let values: [Double]
  private(set) var reads = 0
  init(_ values: [Double] = [0, 1, 2, 3]) { self.values = values }
  func times(in movie: URL) throws -> [Double] {
    reads += 1
    return values
  }
}

private func frames(_ folder: URL) throws -> [CaptureFrame] {
  try Data(contentsOf: folder.appendingPathComponent("frames.jsonl")).split(separator: 10)
    .map { try JSONDecoder().decode(CaptureFrame.self, from: $0) }
}

@Test func exactVideoRecoveryIsTransportable() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let before = try frames(scan.folder)
  let recovery = VideoRecovery(directory: scan.folder)
  #expect(try await recovery.repair(using: Samples([0, 2.0005, 1, 3])))
  #expect(try frames(scan.folder) == before)
  let manifest = try ScanMetadata.manifest(scan.folder)
  #expect(manifest.frameCount == 4 && manifest.depthFrameCount == 4)
  #expect(manifest.device == "Recorder")
  #expect(ISO8601DateFormatter().date(from: manifest.startedAt) == scan.start)
  #expect(manifest.files.contains { $0.path == "session.bin" })
  #expect(manifest.files.contains { $0.path == "session.jsonl" })
  #expect(manifest.recovered?.stage == "finish" && manifest.recovered?.code == "sampleCount")
  #expect(manifest.recovered?.rowsDropped == 0 && manifest.recovered?.samplesWithoutRows == 0)
  let transported = try CaptureArchive.transportManifest(bundle: scan.folder, movieSHA256: String(repeating: "a", count: 64))
  #expect(transported.manifest.recovered == manifest.recovered)
  let row = try #require(CaptureInventory.list(at: scan.root).first)
  #expect(!row.interrupted && CaptureRow(row).details?.duration == 3)
}

@Test func middleAndTrailingEncoderDropsPreserveOnlyMatchedDepth() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  try await VideoRecovery(directory: scan.folder).repair(using: Samples([0, 2]))
  let log = try frames(scan.folder)
  #expect(log.map(\.index) == [0, 1])
  #expect(log.map(\.timestamp) == [0, 2])
  #expect(log.last?.transform[3] == 2 && log.last?.depth?.file == "d2.f16")
  let manifest = try ScanMetadata.manifest(scan.folder)
  #expect(manifest.recovered?.rowsDropped == 2)
  #expect(manifest.depthFrameCount == 2)
  #expect(!manifest.files.contains { $0.path.hasPrefix("d1") || $0.path.hasPrefix("d3") })
  #expect(try Data(contentsOf: scan.folder.appendingPathComponent("d1.f16")) == Data([0, 1]))
}

@Test func extraMovieSamplesKeepTheirSlotsWithoutInventingTracking() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  try await VideoRecovery(directory: scan.folder).repair(using: Samples([0, 1, 1.5, 2, 3, 4]))
  let log = try frames(scan.folder)
  #expect(log.count == 6)
  for index in [2, 5] {
    #expect(log[index].trackingState == "notAvailable" && log[index].depth == nil)
  }
  #expect(log[3].transform[3] == 2 && log[3].index == 3)
  let manifest = try ScanMetadata.manifest(scan.folder)
  #expect(manifest.recovered?.samplesWithoutRows == 2 && manifest.recovered?.rowsDropped == 0)
}

@Test(arguments: [true, false]) func tornOrInvalidLogStopsAtFirstBadRow(partial: Bool) async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let file = scan.folder.appendingPathComponent("frames.jsonl")
  let lines = try Data(contentsOf: file).split(separator: 10)
  var data = Data(lines[0]) + [10] + Data(lines[1]) + [10] + Data("{".utf8)
  if !partial { data.append(10); data.append(contentsOf: lines[3]); data.append(10) }
  try data.write(to: file)
  let recovery = VideoRecovery(directory: scan.folder)
  try await recovery.repair(using: Samples())
  #expect(try Data(contentsOf: recovery.original) == data)
  #expect(try frames(scan.folder).map(\.trackingState) == ["normal", "normal", "notAvailable", "notAvailable"])
  #expect(try ScanMetadata.manifest(scan.folder).recovered?.rowsDropped == (partial ? 1 : 2))
}

@Test func brokenReplayAndOptionalFilesRemainLocal() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let file = scan.folder.appendingPathComponent("session.jsonl")
  try (Data(contentsOf: file) + [123]).write(to: file)
  for name in ["location.jsonl", "d0.f16"] {
    try Data([123]).write(to: scan.folder.appendingPathComponent(name))
  }
  try JSONEncoder().encode(CaptureDetails(siteName: "", duration: -1))
    .write(to: scan.folder.appendingPathComponent("capture-info.json"))
  try await VideoRecovery(directory: scan.folder).repair(using: Samples())
  let manifest = try ScanMetadata.manifest(scan.folder)
  #expect(manifest.device == "Recorder" && manifest.depthFrameCount == 3)
  #expect(Set(manifest.files.map(\.path)).isDisjoint(with:
    ["location.jsonl", "capture-info.json", "session.bin", "session.jsonl", "d0.f16", "d0.u8"]))
  #expect(SessionJournal.replayOmitted(in: scan.folder))
  let row = try #require(CaptureInventory.list(at: scan.root).first)
  #expect(!row.interrupted && row.details == nil)
}

@Test func recoveryWithoutStartUsesFolderDateAndKeepsWriteFailure() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  try Data().write(to: scan.folder.appendingPathComponent("session.jsonl"))
  try SessionRecord.line(.error(stage: "write", code: "appendPixel"), elapsed: 1)
    .write(to: scan.folder.appendingPathComponent("lifecycle.jsonl"))
  let info = try FileManager.default.attributesOfItem(atPath: scan.folder.path)
  let date = try #require((info[.creationDate] ?? info[.modificationDate]) as? Date)
  try await VideoRecovery(directory: scan.folder).repair(using: Samples())
  let manifest = try ScanMetadata.manifest(scan.folder)
  #expect(manifest.startedAt == ISO8601DateFormatter().string(from: date))
  #expect(manifest.device == "Unknown")
  #expect(manifest.recovered?.stage == "write" && manifest.recovered?.code == "appendPixel")
  #expect(SessionJournal.replayOmitted(in: scan.folder))
}

@Test func committedQuarantineStillShowsSavingUntilTheMove() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make(quarantined: true)
  try await VideoRecovery(directory: scan.shelf).repair(using: Samples([0, 1, 2]))
  let row = try #require(CaptureInventory.list(at: scan.root, forPlaces: true).map(CaptureRow.init).first)
  #expect(BuildState(capture: row, job: nil) == .saving)
  #expect(row.details?.duration == 2)
}

@Test func interruptedLogReplacementRetriesFromTheEvidence() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let recovery = VideoRecovery(directory: scan.folder)
  let data = try Data(contentsOf: scan.folder.appendingPathComponent("frames.jsonl"))
  do {
    try await recovery.repair(using: Samples([0, 2, 3])) { throw CancellationError() }
    Issue.record("Expected interruption")
  } catch is CancellationError {}
  #expect(try Data(contentsOf: recovery.original) == data)
  #expect(!FileManager.default.fileExists(atPath: scan.folder.appendingPathComponent("manifest.json").path))
  try await recovery.repair(using: Samples([0, 2, 3]))
  #expect(try ScanMetadata.manifest(scan.folder).recovered?.rowsDropped == 1)
  #expect(try Data(contentsOf: recovery.original) == data)
  #expect(try evidenceFiles(recovery).filter { $0.lastPathComponent.hasPrefix("frames") }.count == 1)
}

@Test func missingFrameZeroIsNeverRebasedOrRetriedUntilAnUpdate() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let before = try frames(scan.folder)
  let reader = Samples([1, 2, 3])
  for _ in 0..<2 { await ScanRepair().restore(at: scan.root, reader: reader) }
  #expect(await reader.reads == 1)
  #expect(try frames(scan.folder) == before)
  let row = try #require(CaptureInventory.list(at: scan.root, forPlaces: true).map(CaptureRow.init).first)
  #expect(BuildState(capture: row, job: nil) == .failed)
  await ScanRepair().restore(at: scan.root, reader: reader, version: "new")
  #expect(await reader.reads == 2)
  #expect(!FileManager.default.fileExists(atPath: scan.folder.appendingPathComponent("manifest.json").path))
}

private struct LockedMovie: MovieSamples {
  func times(in movie: URL) throws -> [Double] { throw CocoaError(.fileReadNoPermission) }
}

@Test func lockedFilesAndActiveRecordingAreDeferred() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let reader = Samples()
  RecordingDirectories.shared.begin(scan.folder)
  await ScanRepair.shared.restore(at: scan.root, reader: reader)
  RecordingDirectories.shared.end(scan.folder)
  #expect(await reader.reads == 0)
  await ScanRepair.shared.restore(at: scan.root, reader: LockedMovie())
  #expect(!VideoRecovery(directory: scan.folder).failed())
  await ScanRepair.shared.restore(at: scan.root, reader: reader)
  #expect(await reader.reads == 1)
  #expect(try CaptureInventory.list(at: scan.root).first?.interrupted == false)
}

@Test func modelAndAreaRemainUntouched() async throws {
  for model in [true, false] {
    let scan = Recording()
    defer { try? FileManager.default.removeItem(at: scan.base) }
    try scan.make(model: model)
    if !model { try Data().write(to: scan.folder.appendingPathComponent("area.json")) }
    let reader = Samples()
    await ScanRepair.shared.restore(at: scan.root, reader: reader)
    #expect(await reader.reads == 0)
    #expect(!FileManager.default.fileExists(atPath: scan.folder.appendingPathComponent("manifest.json").path))
  }
}

@Test(arguments: [0, 1, 2]) func quarantineRestoresCompanionsAcrossInterruptedMoves(moved: Int) async throws {
  let scan = Recording()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: scan.base) }
  try scan.make(quarantined: true)
  let sidecars = ScanSidecars(capture: moved >= 1 ? scan.shelf : scan.folder)
  let upload = LocalCapture(directory: moved >= 2 ? scan.shelf : scan.folder, upload: nil).uploadDirectory
  for folder in [sidecars.directory, upload] { try fm.createDirectory(at: folder, withIntermediateDirectories: true) }
  try Data([3]).write(to: sidecars.meshURL)
  for name in ["upload.json", "archive.plist", "capture.hexcap", "retry.json", "diagnostics"] {
    try Data([4]).write(to: upload.appendingPathComponent(name))
  }
  if moved == 1 { try await VideoRecovery(directory: scan.shelf).repair(using: Samples()) }
  await ScanRepair.shared.restore(at: scan.root, reader: Samples())
  let capture = try #require(CaptureInventory.list(at: scan.root).first)
  #expect(!capture.interrupted && capture.id == scan.id && capture.upload == nil)
  #expect(try Data(contentsOf: ScanSidecars(capture: scan.folder).meshURL) == Data([3]))
  #expect(try fm.contentsOfDirectory(atPath: capture.uploadDirectory.path) == ["diagnostics"])
  #expect(!fm.fileExists(atPath: scan.shelf.path))
}

@Test func occupiedIDLeavesQuarantineAlone() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make(quarantined: true)
  try FileManager.default.createDirectory(at: scan.folder, withIntermediateDirectories: true)
  let reader = Samples()
  await ScanRepair.shared.restore(at: scan.root, reader: reader)
  #expect(await reader.reads == 0)
  #expect(FileManager.default.fileExists(atPath: scan.shelf.path))
}

@Test func neverFinalizedMovieUsesOnlyCompleteFragments() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  // The movie reader can see two samples, with no final duration or trailer.
  #expect(await ScanRepair.shared.stopped(scan.folder, reader: Samples([0, 1])) == .saved)
  #expect(try frames(scan.folder).map(\.timestamp) == [0, 1])
  #expect(try ScanMetadata.manifest(scan.folder).recovered?.rowsDropped == 2)
}

@Test func recoveredFixtureArchive() async throws {
  let scan = Recording()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: scan.base) }
  let fixture = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().appendingPathComponent("Fixtures/bundles/yard-small/bundle")
  try fm.createDirectory(at: scan.folder, withIntermediateDirectories: true)
  for file in try fm.contentsOfDirectory(at: fixture, includingPropertiesForKeys: nil)
  where file.lastPathComponent != "manifest.json" {
    try fm.copyItem(at: file, to: scan.folder.appendingPathComponent(file.lastPathComponent))
  }
  let log = scan.folder.appendingPathComponent("frames.jsonl")
  let original = try Data(contentsOf: log)
  let end = try #require(original.dropLast().lastIndex(of: 10))
  try (original[...end] + Data("{".utf8)).write(to: log)
  try await VideoRecovery(directory: scan.folder).repair(using: Samples((0..<24).map { Double($0) / 12 }))
  let capture = try #require(CaptureInventory.list(at: scan.root).first)
  #expect(!capture.interrupted && capture.manifest?.depthFrameCount == 23)
  #expect(capture.manifest?.location?.horizontalAccuracyM == 5)
  let archive = scan.base.appendingPathComponent("fixture.hexcap")
  try CaptureArchive.write(bundle: scan.folder, to: archive)
  #expect(try CaptureArchive.readManifest(from: archive).recovered?.samplesWithoutRows == 1)
  if let output = ProcessInfo.processInfo.environment["RECOVERED_FIXTURE_ARCHIVE"] {
    try fm.copyItem(at: archive, to: URL(fileURLWithPath: output))
  }
}

private actor Room: APITransport {
  var stops: [String] = []
  var builds: [String] = []
  let scene = UUID()
  let loseReply: Bool

  init(loseReply: Bool) { self.loseReply = loseReply }

  func data(for request: URLRequest) throws -> (Data, HTTPURLResponse) {
    let url = try #require(request.url)
    let body = try #require(try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? [String: Any])
    if url.lastPathComponent == "build" {
      builds.append(try #require(body["scanId"] as? String))
      #expect(body["quality"] == nil)
      if loseReply { throw URLError(.timedOut) }
    } else {
      #expect(url.lastPathComponent == "stop")
      stops.append(try #require(body["stoppedAt"] as? String))
    }
    let quality = builds.isEmpty ? "" : ",\"quality\":\"auto\""
    let json = "{\"id\":\"\(scene)\"\(quality)}"
    return (Data(json.utf8), HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!)
  }
}

@Test(arguments: [true, false]) func recoveredStopAndBuildSurviveRelaunch(loseReply: Bool) async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  try await VideoRecovery(directory: scan.folder).repair(using: Samples())
  let server = Room(loseReply: loseReply)
  let api = URL(string: "https://example.invalid")!
  let signedOut = ServiceConfiguration(baseURL: api)
  #expect(await !RecoveredBuild().submit(scan.folder, configuration: signedOut, transport: server))
  let config = ServiceConfiguration(baseURL: api, writeToken: UUID().uuidString)
  let pass = RecoveredBuild()
  async let sheet = pass.submit(scan.folder, configuration: config, transport: server)
  async let foreground = pass.submit(scan.folder, configuration: config, transport: server)
  _ = await (sheet, foreground)
  for _ in 0..<2 {
    #expect(await RecoveredBuild().submit(scan.folder, configuration: config, transport: server))
  }
  #expect(await server.builds == [scan.id])
  let stops = await server.stops
  #expect(stops == Array(repeating: "2023-11-14T22:13:23.000Z", count: loseReply ? 2 : 1))
}

@Test func oldUploadCannotFreeOrResumeAgainstTheRepairedMovie() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let capture = LocalCapture(directory: scan.folder, upload: nil)
  let file = capture.uploadDirectory.appendingPathComponent("upload.json")
  try FileManager.default.createDirectory(at: capture.uploadDirectory, withIntermediateDirectories: true)
  let id = UUID()
  var upload = try UploadState(bundleID: UUID(uuidString: scan.id)!, name: "Scan", totalBytes: 123)
  upload.apiBase = "https://example.invalid"
  upload.captureID = id.uuidString
  try upload.save(to: file)
  let identifier = "hex.bundle." + scan.id.lowercased()
  #expect(try CaptureInventory.backgroundCapture(at: scan.root, identifier: identifier) == nil)
  upload.storedInCloud = true
  try upload.save(to: file)
  try await VideoRecovery(directory: scan.folder).repair(using: Samples())
  #expect(!FileManager.default.fileExists(atPath: file.path))
  #expect(try CaptureInventory.backgroundCapture(at: scan.root, identifier: identifier) == nil)
  try upload.save(to: file)
  let row = try #require(CaptureInventory.list(at: scan.root).first)
  #expect(StoredScans.candidate(row, api: URL(string: upload.apiBase!)!) == nil)
  #expect(throws: (any Error).self) {
    try CaptureInventory.markStored(capture, as: StoredScan(captureID: id, bytes: 123))
  }
  #expect(!capture.freed)
}

@Test(arguments: [true, false]) func deletingARepairedScanLeavesNoEvidence(quarantined: Bool) async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make(quarantined: quarantined)
  #expect(await ScanRepair().restore(at: scan.root, reader: Samples()).count == 1)
  let kept = quarantined ? "Quarantine/ScanRecovery" : "ScanRecovery"
  let evidence = scan.base.appendingPathComponent(kept + "/" + scan.id)
  let other = scan.base.appendingPathComponent(kept + "/another")
  try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
  #expect(FileManager.default.fileExists(atPath: evidence.path))
  try VideoRecovery(directory: scan.folder).removeEvidence()
  #expect(!FileManager.default.fileExists(atPath: evidence.path))
  #expect(FileManager.default.fileExists(atPath: other.path))
  #expect(FileManager.default.fileExists(atPath: scan.folder.appendingPathComponent("rgb.mov").path))
}

private struct NoModel: ModelRebuilding {
  func build(_ directory: URL, engine: ModelEngine,
    update: @escaping @Sendable (ModelUpdate) async -> Void) async throws {
    Issue.record("A video started model reconstruction")
  }
}

@Test @MainActor func launchUploadsRestoredQuarantine() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make(quarantined: true)
  let queue = CaptureUploadQueue(fixtureAPI: InProcessFixtureCaptureAPI())
  queue.recoveryReader = Samples()
  await queue.resumeQueued(root: scan.root, models: ModelQueue(renderer: NoModel()))
  #expect(queue.states[scan.id]?.uploadComplete == true)
  #expect(try ScanMetadata.manifest(scan.folder).recovered != nil)
}

@Test func backgroundSessionUsesFreshPartsForTheSameScanID() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  try await VideoRecovery(directory: scan.folder).repair(using: Samples())
  let capture = LocalCapture(directory: scan.folder, upload: nil)
  let uploader = try BundleUploader(directory: capture.uploadDirectory, bundle: scan.folder,
    scanID: UUID(uuidString: scan.id), apiBase: URL(string: "https://example.invalid")!,
    token: { "" })
  let identifier = await uploader.sessionIdentifier
  let old = "hex.bundle." + scan.id.lowercased()
  #expect(identifier != old)
  #expect(await uploader.snapshot.placement == nil)
  #expect(try CaptureInventory.backgroundCapture(at: scan.root, identifier: old) == nil)
  let reattached = try CaptureInventory.backgroundCapture(at: scan.root, identifier: identifier)
  #expect(reattached?.upload?.bundleID.uuidString == scan.id)
}

private actor SlowMovie: MovieSamples {
  let result: [Double]
  init(_ result: [Double] = [0, 1, 2, 3]) { self.result = result }
  var blocked = true
  private(set) var started = false
  func release() { blocked = false }
  func times(in movie: URL) async throws -> [Double] {
    started = true
    while blocked { try await Task.sleep(for: .milliseconds(10)) }
    return result
  }
}

@Test @MainActor func ordinaryUploadDoesNotWaitForAStalledRepair() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let ready = scan.root.appendingPathComponent(UUID().uuidString)
  let fixture = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().appendingPathComponent("Fixtures/bundles/yard-small/bundle")
  try FileManager.default.copyItem(at: fixture, to: ready)
  let queue = CaptureUploadQueue(fixtureAPI: InProcessFixtureCaptureAPI())
  let reader = SlowMovie()
  queue.recoveryReader = reader
  let pass = Task { await queue.resumeQueued(root: scan.root, models: ModelQueue(renderer: NoModel())) }
  let deadline = ContinuousClock.now + .seconds(30)
  while ContinuousClock.now < deadline {
    if await reader.started, queue.states[ready.lastPathComponent]?.uploadComplete == true { break }
    try await Task.sleep(for: .milliseconds(10))
  }
  #expect(await reader.started)
  #expect(queue.states[ready.lastPathComponent]?.uploadComplete == true)
  #expect(queue.states[scan.id] == nil)
  // Stop publishes directly, even when the launch pass still owns the reader.
  let justSaved = scan.root.appendingPathComponent(UUID().uuidString)
  try FileManager.default.copyItem(at: fixture, to: justSaved)
  await queue.enqueue(LocalCapture(directory: justSaved, upload: nil))
  #expect(queue.states[justSaved.lastPathComponent]?.uploadComplete == true)
  await reader.release()
  await pass.value
  #expect(queue.states[scan.id]?.uploadComplete == true)
}

@Test @MainActor func finishedRepairRefreshesPlacesEvenWhenItFailed() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let queue = CaptureUploadQueue(fixtureAPI: InProcessFixtureCaptureAPI())
  let reader = SlowMovie([1, 2, 3])
  queue.recoveryReader = reader
  let pass = Task { await queue.resumeQueued(root: scan.root, models: ModelQueue(renderer: NoModel())) }
  let deadline = ContinuousClock.now + .seconds(30)
  while ContinuousClock.now < deadline {
    if await reader.started, queue.uploadRevision > 0 { break }
    try await Task.sleep(for: .milliseconds(10))
  }
  #expect(await reader.started)
  let revision = queue.uploadRevision
  await reader.release()
  await pass.value
  #expect(VideoRecovery(directory: scan.folder).failed())
  #expect(queue.uploadRevision > revision)
}

private func evidenceFiles(_ scan: VideoRecovery) throws -> [URL] {
  let files = FileManager.default.enumerator(at: scan.evidence, includingPropertiesForKeys: nil)
  return try (files?.allObjects as? [URL] ?? []).filter {
    try $0.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true
  }
}

@Test(arguments: ["new", "old", "invalid"])
func restoreMergesBothCompanionsAndKeepsEveryConflict(place: String) async throws {
  let scan = Recording()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: scan.base) }
  try scan.make(quarantined: true)
  let recovery = VideoRecovery(directory: scan.shelf)
  try await recovery.repair(using: Samples())
  let home = ScanSidecars(capture: scan.folder), original = ScanSidecars(capture: scan.shelf)
  let homeID = UUID(), originalID = UUID()
  try ScanVisit(sceneID: originalID).save(scan.shelf)
  try ScanVisit(sceneID: homeID).save(scan.folder)
  let recent = home.directory.appendingPathComponent("place.json")
  let old = original.directory.appendingPathComponent("place.json")
  if place == "invalid" { try Data([1]).write(to: recent) }
  try fm.setAttributes([.modificationDate: place == "old" ? scan.start : Date().addingTimeInterval(3600)],
    ofItemAtPath: recent.path)
  let other = try Data(contentsOf: place == "new" ? old : recent)
  try Data([2]).write(to: home.meshURL)
  try Data([3]).write(to: original.meshURL)
  for (folder, name) in [(scan.folder, "home"), (scan.shelf, "shelf")] {
    let nested = LocalCapture(directory: folder, upload: nil).uploadDirectory.appendingPathComponent("nested")
    try fm.createDirectory(at: nested, withIntermediateDirectories: true)
    try Data(name.utf8).write(to: nested.appendingPathComponent(name))
    try Data(name.utf8).write(to: nested.appendingPathComponent("duplicate"))
  }
  await ScanRepair().restore(at: scan.root, reader: Samples())
  #expect(fm.fileExists(atPath: scan.folder.path))
  #expect(ScanVisit.read(scan.folder)?.sceneID == (place == "new" ? homeID : originalID))
  #expect(try Data(contentsOf: home.meshURL) == Data([3]))
  let saved = try evidenceFiles(recovery).map { try Data(contentsOf: $0) }
  for bytes in [other, Data([2]), Data("home".utf8)] { #expect(saved.contains(bytes)) }
  let nested = LocalCapture(directory: scan.folder, upload: nil).uploadDirectory.appendingPathComponent("nested")
  for name in ["home", "shelf", "duplicate"] {
    #expect(try Data(contentsOf: nested.appendingPathComponent(name)) == Data((name == "home" ? "home" : "shelf").utf8))
  }
}

@Test func occupiedRecordingShowsQuarantineAsFailed() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  try await VideoRecovery(directory: scan.folder).repair(using: Samples())
  try scan.make(quarantined: true)
  let reader = Samples()
  await ScanRepair().restore(at: scan.root, reader: reader)
  #expect(await reader.reads == 0)
  let rows = try CaptureInventory.list(at: scan.root, forPlaces: true).map(CaptureRow.init)
  let row = try #require(rows.first { $0.id == "quarantine/" + scan.id })
  #expect(BuildState(capture: row, job: nil) == .failed)
  #expect(try VideoRecovery(directory: scan.shelf).candidate())
}

private actor BrokenReader: MovieSamples {
  private(set) var reads = 0
  let error: NSError
  init(_ error: NSError) { self.error = error }
  func times(in movie: URL) throws -> [Double] {
    reads += 1
    throw error
  }
}

@Test(arguments: [NSError(domain: "AVFoundationErrorDomain", code: -11800),
  CocoaError(.fileReadCorruptFile) as NSError])
func threeReaderFailuresPersistAcrossLaunchesButNotUpdates(error: NSError) async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let reader = BrokenReader(error)
  for _ in 0..<2 { await ScanRepair().restore(at: scan.root, reader: reader) }
  for error in [CocoaError(.fileReadNoPermission) as NSError, CocoaError(.fileWriteOutOfSpace) as NSError,
    NSError(domain: NSPOSIXErrorDomain, code: Int(ENOSPC))] {
    let wrapped = NSError(domain: "AVFoundationErrorDomain", code: -11800,
      userInfo: [NSUnderlyingErrorKey: error])
    await ScanRepair().restore(at: scan.root, reader: BrokenReader(wrapped))
  }
  #expect(!VideoRecovery(directory: scan.folder).failed())
  for _ in 0..<2 { await ScanRepair().restore(at: scan.root, reader: reader) }
  #expect(await reader.reads == 3)
  let row = try #require(CaptureInventory.list(at: scan.root, forPlaces: true).map(CaptureRow.init).first)
  #expect(BuildState(capture: row, job: nil) == .failed)
  await ScanRepair().restore(at: scan.root, reader: reader, version: "next")
  #expect(await reader.reads == 4)
  #expect(!VideoRecovery(directory: scan.folder).failed(version: "next"))
}

private struct LockedDuringRead: MovieSamples {
  let noTrack: Bool
  func times(in movie: URL) throws -> [Double] {
    // Deny the second open even under a privileged test runner.
    try FileManager.default.moveItem(at: movie, to: movie.appendingPathExtension("hidden"))
    if noTrack { throw VideoRecovery.Failure.unreadableMovie }
    return []
  }
}

@Test(arguments: [true, false]) func emptyResultRechecksAccess(noTrack: Bool) async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let movie = scan.folder.appendingPathComponent("rgb.mov")
  for _ in 0..<3 {
    let outcome = await ScanRepair().stopped(scan.folder, reader: LockedDuringRead(noTrack: noTrack))
    #expect(outcome == .deferred)
    try FileManager.default.moveItem(at: movie.appendingPathExtension("hidden"), to: movie)
  }
  #expect(!VideoRecovery(directory: scan.folder).failed())
  #expect(await ScanRepair().stopped(scan.folder, reader: Samples()) == .saved)
}

@Test @MainActor func confirmedRecoveryNeverFreesRawFiles() async throws {
  let scan = Recording()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: scan.base) }
  try scan.make()
  try Data([123]).write(to: scan.folder.appendingPathComponent("session.jsonl"))
  try await VideoRecovery(directory: scan.folder).repair(using: Samples([0, 2]))
  let api = URL(string: "https://example.invalid")!
  let config = ServiceConfiguration(baseURL: api, writeToken: UUID().uuidString)
  #expect(await RecoveredBuild().submit(scan.folder, configuration: config, transport: Room(loseReply: false)))
  let id = UUID()
  var upload = try UploadState(bundleID: UUID(uuidString: scan.id)!, name: "Scan", totalBytes: 123)
  upload.apiBase = api.absoluteString
  upload.captureID = id.uuidString
  upload.storedInCloud = true
  let capture = LocalCapture(directory: scan.folder, upload: upload)
  try fm.createDirectory(at: capture.uploadDirectory, withIntermediateDirectories: true)
  try upload.save(to: capture.uploadDirectory.appendingPathComponent("upload.json"))
  let files = try fm.contentsOfDirectory(at: scan.folder, includingPropertiesForKeys: nil)
  let before = try files.map { try Data(contentsOf: $0) }
  #expect(StoredScans.candidate(capture, api: api) == nil)
  let freed = await StoredScanSweep().run(root: scan.root, api: api, idle: { _ in true },
    poster: { _ in }, confirm: { _ in [id: 123] })
  #expect(freed == 0)
  let stored = StoredScan(captureID: id, bytes: 123)
  #expect(throws: (any Error).self) { try CaptureInventory.markStored(capture, as: stored) }
  #expect(!capture.freed)
  #expect(files.map { try? Data(contentsOf: $0) } == before)
  try JSONEncoder().encode(stored).write(to: scan.folder.appendingPathComponent(StoredScan.file))
  StoredScans.clear(capture)
  #expect(files.map { try? Data(contentsOf: $0) } == before)
}

@Test func repairPreservesCurrentLogTornLifecycleAndPaidIntent() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let capture = LocalCapture(directory: scan.folder, upload: nil)
  try CloudRefineIntent.confirm(for: capture)
  let intent = try Data(contentsOf: CloudRefineIntent.url(for: capture))
  let recovery = VideoRecovery(directory: scan.folder)
  let lifecycle = scan.folder.appendingPathComponent("lifecycle.jsonl")
  let torn = try Data(contentsOf: lifecycle) + Data("{".utf8)
  try torn.write(to: lifecycle)
  try Data([123]).write(to: scan.folder.appendingPathComponent("session.jsonl"))
  let log = scan.folder.appendingPathComponent("frames.jsonl")
  let original = try Data(contentsOf: log)
  do {
    try await recovery.repair(using: Samples([0, 2])) { throw CancellationError() }
    Issue.record("Expected interruption")
  } catch is CancellationError {}
  let changed = original + Data("partial".utf8)
  try changed.write(to: log)
  try await recovery.repair(using: Samples([0, 2]))
  #expect(try Data(contentsOf: recovery.original) == original)
  #expect(!CloudRefineIntent.pending(for: capture))
  let saved = try evidenceFiles(recovery).map { try Data(contentsOf: $0) }
  for bytes in [torn, changed, intent] { #expect(saved.contains(bytes)) }
}

@Test func emptyMovieWithAccessHasABoundedRetry() async throws {
  let scan = Recording()
  defer { try? FileManager.default.removeItem(at: scan.base) }
  try scan.make()
  let reader = Samples([])
  for _ in 0..<4 { await ScanRepair().restore(at: scan.root, reader: reader) }
  #expect(await reader.reads == 3)
  #expect(VideoRecovery(directory: scan.folder).failed())
}

@Test func mergeContinuesAfterConflictWasSetAside() async throws {
  let scan = Recording()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: scan.base) }
  try scan.make(quarantined: true)
  let recovery = VideoRecovery(directory: scan.shelf)
  try await recovery.repair(using: Samples())
  let original = ScanSidecars(capture: scan.shelf), home = ScanSidecars(capture: scan.folder)
  let prior = recovery.evidence.appendingPathComponent("companions-before-kill/ScanData")
  for folder in [original.directory, home.directory, prior] {
    try fm.createDirectory(at: folder, withIntermediateDirectories: true)
  }
  let copy = prior.appendingPathComponent(home.meshURL.lastPathComponent)
  try Data([1]).write(to: copy)
  try Data([2]).write(to: original.meshURL)
  try CloudRefineIntent.confirm(for: LocalCapture(directory: scan.folder, upload: nil))
  let restored = await ScanRepair().restore(at: scan.root, reader: Samples())
  #expect(restored.map(\.id) == [scan.id])
  #expect(try Data(contentsOf: copy) == Data([1]))
  #expect(try Data(contentsOf: home.meshURL) == Data([2]))
  #expect(!CloudRefineIntent.pending(for: LocalCapture(directory: scan.folder, upload: nil)))
}
