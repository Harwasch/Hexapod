import Capture
import Globe
import Foundation
import Testing
import Upload
@testable import AppSupport

private struct DecemberLibrary {
  let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  var root: URL { base.appendingPathComponent("Captures") }
  let fixtures = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Fixtures")

  // The December writer predates engine, original, and session.jsonl. Keep the wire
  // shape independent of today's encoder. The 4032×3024 test JPEG uses quality 100.
  func scan(_ id: String, model: Bool = true) throws -> URL {
    let directory = root.appendingPathComponent(id)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let frame = """
      {"index":0,"timestamp":0,"transform":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1],\
      "intrinsics":[2800,0,2016,0,2800,1512,0,0,1],"imageWidth":4032,"imageHeight":3024,\
      "trackingState":"normal","exposureDurationS":0.004,"iso":200}
      """
    var files: [String] = []
    func member(_ name: String, _ data: Data) throws {
      try data.write(to: directory.appendingPathComponent(name))
      files.append(#"{"path":"\#(name)","bytes":\#(data.count)}"#)
    }
    let source = fixtures.appendingPathComponent("bundles/yard-small/bundle")
    let timeline = try Data(contentsOf: source.appendingPathComponent("frames.jsonl"))
    try member("frames.jsonl", timeline)
    for i in 0..<24 {
      for suffix in ["f16", "u8"] {
        let name = String(format: "depth_%08d.", i) + suffix
        try member(name, Data(contentsOf: source.appendingPathComponent(name)))
      }
    }
    if model {
      try member("still_00000000.jpg", Data(contentsOf: fixtures.appendingPathComponent("legacy-still.jpg")))
      let stills = #"[{"file":"still_00000000.jpg","blurPixels":1.2,"frame":\#(frame)}]"#
      try member("stills.json", Data(stills.utf8))
    } else {
      try member("rgb.mov", Data(contentsOf: fixtures.appendingPathComponent("bundles/yard-small/bundle/rgb.mov")))
    }
    let mode = model ? #""mode":"model","stillLog":"stills.json""# : #""mode":"splat","video":"rgb.mov""#
    let json = """
      {"version":\(model ? 2 : 1),"format":"hex-capture","device":"iPhone16,2",\
      "startedAt":"2026-12-\(model ? 15 : 16)T21:52:01Z","frameCount":24,"frameLog":"frames.jsonl",\
      "depthFrameCount":24,"smoothedDepthFrameCount":0,\(mode),"files":[\(files.joined(separator: ","))]}
      """
    try Data(json.utf8).write(to: directory.appendingPathComponent("manifest.json"))
    return directory
  }

  func upload(_ id: String, _ json: String) throws {
    let directory = base.appendingPathComponent("Uploads/\(id)")
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    try Data(json.utf8).write(to: directory.appendingPathComponent("upload.json"))
  }
}

private struct UnexpectedBuild: ModelRebuilding {
  func build(_ directory: URL, engine: ModelEngine,
    update: @escaping @Sendable (ModelUpdate) async -> Void) async throws {
    Issue.record("Started reconstruction of \(directory.lastPathComponent) on launch")
    throw CaptureError.unsupported
  }
}

@Test @MainActor func decemberUpgradeDoesNotCreateJobs() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  let model = try library.scan("model")
  _ = try library.scan("splat", model: false)
  let scans = try LocalCapture.list(at: library.root)
  #expect(scans.map(\.id) == ["model", "splat"])
  #expect(scans.first?.isModel == true && scans.first?.hasVideo == false)
  #expect(scans.last?.canTrainSplat == true)
  let gallery = scans.map(CaptureRow.init)
  #expect(gallery.map { $0.manifest?.version } == [2, 1])
  #expect(gallery.map { $0.video.lastPathComponent } == ["still_00000000.jpg", "rgb.mov"])
  #expect(gallery.first?.symbol == "triangle")
  #expect(try ModelSamples(model).stills.count == 1)
  let queue = ModelQueue(renderer: UnexpectedBuild())
  queue.environment(foreground: true)
  await queue.restore(root: library.root)
  #expect(queue.jobs.isEmpty && queue.active == nil)
  #expect(!FileManager.default.fileExists(atPath: ScanSidecars(capture: model).job.path))
  await Task.yield()
}

@Test func decemberPartialAndCorruptFilesSurviveRelaunch() throws {
  let library = DecemberLibrary()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: library.base) }
  let partial = library.root.appendingPathComponent("partial")
  try fm.createDirectory(at: partial, withIntermediateDirectories: true)
  let jpg = try Data(contentsOf: library.fixtures.appendingPathComponent("legacy-still.jpg"))
  try jpg.write(to: partial.appendingPathComponent("still_00000000.jpg"))
  let broken = try library.scan("broken")
  try Data("{".utf8).write(to: broken.appendingPathComponent("manifest.json"))
  _ = try library.scan("upload")
  try library.upload("upload", "{")
  for _ in 0..<2 {
    let rows = try LocalCapture.list(at: library.root)
    #expect(rows.map(\.id) == ["broken", "partial", "upload"])
    #expect(rows.allSatisfy { $0.interrupted })
    #expect(rows.allSatisfy { $0.directory.path.contains("/Quarantine/Captures/") })
  }
  #expect(try Data(contentsOf: library.base.appendingPathComponent("Quarantine/Uploads/upload/upload.json")) == Data("{".utf8))
  #expect(try Data(contentsOf: library.base.appendingPathComponent("Quarantine/Captures/partial/still_00000000.jpg")) == jpg)
}

@Test func decemberUploadMigration() throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  for id in ["legacy", "background", "progress"] { _ = try library.scan(id) }
  let common = #""version":1,"name":"Field","totalBytes":10485760,"apiBase":"https://example.org/api/v1""#
  try library.upload("legacy", """
    {\(common),"bundleID":"\(UUID())","completed":[],"lastError":"Upload needs retry"}
    """)
  try library.upload("background", """
    {\(common),"bundleID":"\(UUID())","captureID":"\(UUID())","fileID":"\(UUID())","partSize":5242880,\
    "completed":[{"partNumber":1,"etag":"one"}],"paused":true}
    """)
  try library.upload("progress", """
    {\(common),"bundleID":"\(UUID())","partSize":5242880,"partsCompleted":1,"partsTotal":2}
    """)
  let rows = try LocalCapture.list(at: library.root)
  #expect(rows.count == 3 && !rows.contains(where: \.interrupted))
  let upload = try #require(rows.first { $0.id == "legacy" }?.upload)
  #expect(upload.paused == true && upload.lastError == nil)
  let background = try #require(rows.first { $0.id == "background" }?.upload)
  #expect(try background.nextPart() == 2 && background.progress == 0.5)
  let identifier = "hex.bundle." + background.bundleID.uuidString.lowercased()
  #expect(try CaptureInventory.backgroundCapture(at: library.root, identifier: identifier)?.id == "background")
  #expect(try CaptureInventory.backgroundCapture(at: library.root, identifier: "other") == nil)
  let progress = try #require(rows.first { $0.id == "progress" }?.upload)
  // A legacy presign count is not storage-confirmed bytes, so it no longer shows as progress.
  #expect(try progress.nextPart() == 1 && progress.progress == 0)
}

@Test @MainActor func corruptJournalJobsAndDuplicateUploadsNeverReachWorkers() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  let fm = FileManager.default
  for id in ["truncated", "bad-row", "huge-offset", "progress", "wrong-owner", "duplicate-a",
             "duplicate-b", "old-auto", "bad-stills", "upload-progress", "bad-checkpoints"] {
    let directory = try library.scan(id)
    let journal = directory.appendingPathComponent("session.jsonl")
    switch id {
    case "bad-row": try Data("{broken}\n".utf8).write(to: journal)
    case "truncated":
      try (SessionRecord.line(.finish, elapsed: 0) + Data("{".utf8)).write(to: journal)
    case "huge-offset":
      try SessionRecord.line(.mesh(time: 0, anchor: UUID(), ply: .init(offset: .max, bytes: 1)), elapsed: 0)
        .write(to: journal)
    case "bad-stills":
      let url = directory.appendingPathComponent("stills.json")
      let data = try Data(contentsOf: url)
      try Data(repeating: 0, count: data.count).write(to: url)
    case "duplicate-a", "duplicate-b":
      try library.upload(id, """
        {"version":1,"bundleID":"495FCDDA-855D-4D82-B7A9-141B4F69F74B","name":"Field",\
        "apiBase":"https://example.org/api/v1","totalBytes":1024,"completed":[]}
        """)
    case "upload-progress":
      try library.upload(id, """
        {"version":1,"bundleID":"\(UUID())","name":"Field","totalBytes":1024,"serverProgress":1e99}
        """)
    default:
      let files = ScanSidecars(capture: directory)
      try fm.createDirectory(at: files.directory, withIntermediateDirectories: true)
      var job = ModelJob(id: id == "wrong-owner" ? "other" : id, engine: .triangles,
        startedAt: "2026-12-15T21:52:01Z", output: "model.usdz")
      job.phase = .running
      if id == "bad-checkpoints" { try Data([1]).write(to: files.checkpoints) }
      if id == "progress" { job.progress = 1e99 }
      try JSONEncoder().encode(job).write(to: files.job)
    }
  }
  let rows = try LocalCapture.recover(at: library.root).map(CaptureRow.init)
  #expect(rows.count == 11)
  #expect(rows.filter { !$0.local.interrupted }.map(\.id) == ["duplicate-a", "old-auto"])
  for row in rows where row.local.interrupted {
    #expect(row.local.quarantined && row.manifest == nil && row.local.upload == nil)
    #expect(fm.fileExists(atPath: row.local.directory.appendingPathComponent("still_00000000.jpg").path))
  }
  let queue = ModelQueue(renderer: UnexpectedBuild())
  queue.environment(foreground: true)
  queue.restore(rows.map(\.local))
  #expect(queue.jobs.isEmpty)
  #if DEBUG
    let uploads = CaptureUploadQueue(fixtureAPI: InProcessFixtureCaptureAPI())
    await uploads.resumeQueued(root: library.root, models: queue)
    #expect(queue.jobs.isEmpty)
    #expect(Set(uploads.states.keys) == ["duplicate-a", "old-auto"])
  #endif
}

@Test @MainActor func defaultsAndCaptureChooserTolerateOldValues() throws {
  let key = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: key))
  defer { defaults.removePersistentDomain(forName: key) }
  defaults.set(["invalid"], forKey: ModelEngine.key)
  defaults.set("retired", forKey: "hex.piece.capture")
  defaults.set("not-a-url", forKey: "hex.api.baseURL")
  #expect(ModelEngine.selected(in: defaults) == .triangles)
  let registry = PieceRegistry(defaults: defaults)
  #expect(registry.configuration.apiRoot == nil)
  #expect(throws: ProviderError.self) { try registry.makeCamera(useTestChoices: true) }
  defaults.set("removed", forKey: ModelEngine.key)
  #expect(ModelEngine.selected(in: defaults) == .triangles)
}

@Test @MainActor func userRequestedLegacyBuildSurvivesRestartWithoutStartingOnItsOwn() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  let directory = try library.scan("walk")
  let manifest = try #require(ModelQueue.manifest(directory))
  let first = ModelQueue(renderer: UnexpectedBuild())
  first.enqueue(directory, manifest: manifest)
  let restored = ModelQueue(renderer: UnexpectedBuild())
  restored.environment(foreground: true)
  await restored.restore(root: library.root)
  #expect(restored.awaitingResume == ["walk"])
  #expect(restored.active == nil && restored.jobs["walk"]?.phase == .paused)
}

@Test func quarantineNeverMasksAReplacementOrBlocksHealthyScans() throws {
  let library = DecemberLibrary()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: library.base) }
  let damaged = try library.scan("reused")
  try Data("{".utf8).write(to: damaged.appendingPathComponent("manifest.json"))
  let isolated = try #require(LocalCapture.list(at: library.root).first)
  #expect(isolated.quarantined)
  _ = try library.scan("reused")
  let rows = try LocalCapture.list(at: library.root).map(CaptureRow.init)
  #expect(Set(rows.map(\.id)).count == 2)
  #expect(rows.filter { !$0.local.quarantined }.map(\.id) == ["reused"])
  #expect(try Data(contentsOf: isolated.directory.appendingPathComponent("manifest.json")) == Data("{".utf8))

  let blocked = DecemberLibrary()
  defer { try? fm.removeItem(at: blocked.base) }
  _ = try blocked.scan("healthy")
  let bad = try blocked.scan("partial")
  try fm.removeItem(at: bad.appendingPathComponent("manifest.json"))
  let target = blocked.base.appendingPathComponent("Quarantine/Captures")
  try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
  try Data([1]).write(to: target)
  let visible = try LocalCapture.list(at: blocked.root)
  #expect(visible.map(\.id) == ["healthy", "partial"])
  #expect(visible.last?.quarantined == true && visible.last?.directory.path == bad.path)
  #expect(fm.fileExists(atPath: bad.appendingPathComponent("still_00000000.jpg").path))
}

@Test func historicalPlacesIncludeRemnantsWithoutRestoringThemToWorkers() throws {
  let library = DecemberLibrary()
  let fm = FileManager.default
  defer { try? fm.removeItem(at: library.base) }
  let scene = UUID()
  let movie = try library.scan("movie", model: false)
  try Data(#"{"sceneId":"\#(scene)","duration":2}"#.utf8)
    .write(to: movie.appendingPathComponent("capture-info.json"))
  let broken = try library.scan("model")
  try ScanVisit(sceneID: scene).save(broken)
  try Data("{".utf8).write(to: broken.appendingPathComponent("manifest.json"))
  let discarded = library.base.appendingPathComponent("DiscardedScans/model")
  try fm.createDirectory(at: discarded, withIntermediateDirectories: true)
  try Data("partial".utf8).write(to: discarded.appendingPathComponent("session.jsonl"))
  try fm.createDirectory(at: library.root.appendingPathComponent("empty"), withIntermediateDirectories: true)
  try library.upload("orphan", "{}")
  // Places shows the damaged scan where it lies. The full check sets it aside.
  let first = try CaptureInventory.list(at: library.root, forPlaces: true).map(CaptureRow.init)
  #expect(Set(first.map(\.id)) == ["movie", "isolated/model", "discarded/model", "isolated/empty", "remnant/orphan"])
  #expect(fm.fileExists(atPath: broken.path))
  #expect(try LocalCapture.list(at: library.root).filter { !$0.quarantined }.map(\.id) == ["movie"])
  for _ in 0..<2 {
    let rows = try CaptureInventory.list(at: library.root, forPlaces: true).map(CaptureRow.init)
    #expect(Set(rows.map(\.id)) == ["movie", "quarantine/model", "discarded/model", "isolated/empty", "remnant/orphan"])
    let known = ScanPlace.grouped(rows).first { $0.id == .scene(scene) }
    #expect(known?.scans.count == 2)
    #expect(rows.filter { !$0.local.interrupted }.map(\.id) == ["movie"])
    #expect(try Data(contentsOf: discarded.appendingPathComponent("session.jsonl")) == Data("partial".utf8))
  }
}

private actor SlowFirstUpload: FixtureCaptureServing {
  var starts = 0
  var overtook = false
  func store(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async throws -> UploadState {
    starts += 1
    if starts == 1 {
      let deadline = ContinuousClock.now + .seconds(2)
      while starts < 5 && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(10)) }
      overtook = starts == 5
    }
    throw UploadError.http(410)
  }
  func refine(_ capture: LocalCapture) async throws -> UploadState { throw UploadError.invalidState }
  func status(_ capture: LocalCapture) async throws -> CatalogCaptureState { throw UploadError.invalidState }
}

@Test @MainActor func theFifthUploadUsesAnyFreeSlot() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  for i in 1...5 { _ = try library.scan("scan-\(i)", model: false) }
  let api = SlowFirstUpload()
  let queue = CaptureUploadQueue(fixtureAPI: api)
  await queue.resumeQueued(root: library.root, models: ModelQueue(renderer: UnexpectedBuild()))
  #expect(await api.overtook)
}

private actor RefreshStore: FixtureCaptureServing {
  private(set) var starts = 0
  var released = false
  func release() { released = true }
  func store(_ capture: LocalCapture, siteName: String?, siteID: UUID?) async throws -> UploadState {
    starts += 1
    while !released { try await Task.sleep(for: .milliseconds(10)) }
    throw URLError(.timedOut)
  }
  func refine(_ capture: LocalCapture) async throws -> UploadState { throw UploadError.invalidState }
  func status(_ capture: LocalCapture) async throws -> CatalogCaptureState { throw UploadError.invalidState }
}

@Test @MainActor func backgroundingDuringPreparationStillRequestsARefresh() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  let folder = try library.scan("first", model: false)
  let api = RefreshStore()
  let queue = CaptureUploadQueue(fixtureAPI: api)
  let preparing = Task { await queue.enqueue(LocalCapture(directory: folder, upload: nil)) }
  let deadline = ContinuousClock.now + .seconds(30)
  while await api.starts == 0 && ContinuousClock.now < deadline { await Task.yield() }
  #expect(await api.starts == 1)
  #expect(queue.hasUnfinishedUploads)
  await api.release()
  await preparing.value
}

@Test @MainActor func aColdRefreshKeepsADeferredUploadEligible() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  let folder = try library.scan("deferred", model: false)
  let state = try UploadState(name: "Office", totalBytes: 716_000_000)
  let capture = LocalCapture(directory: folder, upload: state)
  var book = UploadRetryBook(started: Date())
  book.failed(URLError(.timedOut), now: Date())
  book.save(capture.uploadDirectory)
  let queue = CaptureUploadQueue(fixtureAPI: RefreshStore())
  await queue.enqueue(capture)
  #expect(queue.hasUnfinishedUploads)
}

@Test @MainActor func expiredRefreshDoesNotStartMoreArchives() async throws {
  let library = DecemberLibrary()
  defer { try? FileManager.default.removeItem(at: library.base) }
  for i in 1...5 { _ = try library.scan("scan-\(i)", model: false) }
  let api = RefreshStore()
  let queue = CaptureUploadQueue(fixtureAPI: api)
  let work = Task { await queue.resumeQueued(root: library.root, models: ModelQueue(renderer: UnexpectedBuild())) }
  let deadline = ContinuousClock.now + .seconds(30)
  while await api.starts < 4 && ContinuousClock.now < deadline { await Task.yield() }
  #expect(await api.starts == 4)
  work.cancel()
  await api.release()
  await work.value
  #expect(await api.starts == 4)
}
