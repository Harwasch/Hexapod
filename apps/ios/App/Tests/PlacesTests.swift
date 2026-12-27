import Foundation
import LiveLink
import Testing
@testable import AppSupport

@Test func placesUseSceneIdentityAndKeepUnmatchedScansSeparate() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let site = UUID(), scene = UUID()
  func row(_ id: String, _ sceneID: UUID?) throws -> CaptureRow {
    let directory = root.appendingPathComponent("Captures/\(id)")
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let details = CaptureDetails(siteName: "Ranch", siteID: site, duration: 1)
    try JSONEncoder().encode(details).write(to: directory.appendingPathComponent("capture-info.json"))
    if let sceneID { try ScanVisit(sceneID: sceneID).save(directory) }
    return CaptureRow(LocalCapture(directory: directory, upload: nil))
  }
  let a = try row("a", scene), b = try row("b", scene)
  let places = try ScanPlace.grouped([row("c", UUID()), a, row("d", nil), b, row("e", nil)])
  #expect(places.count == 4)
  #expect(places.map(\.date) == places.map(\.date).sorted(by: >))
  let visits = try #require(places.first { $0.id == .scene(scene) })
  #expect(Set(visits.scans.map(\.id)) == ["a", "b"])
  #expect(visits.scans.first?.date == max(a.date, b.date))
  try ScanVisit(sceneID: scene, name: "Workshop", quality: .high).save(a.local.directory)
  try ScanVisit(sceneID: scene).save(a.local.directory)
  let restored = CaptureRow(a.local)
  #expect(restored.visit?.quality == .high)
  #expect(restored.placeName == "Workshop")
  #expect(!FileManager.default.fileExists(atPath: a.local.directory.appendingPathComponent("place.json").path))
}

@Test @MainActor func onlyStreamingShowsLiveAndInterruptionWins() {
  let start = Date(), scan = UUID(), scene = UUID()
  let room = RoomActivity()
  room.begin(scan)
  #expect(RecordingChip(phase: .recording(start), streaming: room.streaming) == .hidden)
  room.update(scan, streaming: true, scene: scene)
  #expect(room.liveScene == scene)
  #expect(RecordingChip(phase: .recording(start), streaming: room.streaming) == .live)
  room.update(scan, streaming: false)
  #expect(room.liveScene == nil)
  #expect(RecordingChip(phase: .recording(start), streaming: room.streaming) == .reconnecting)
  for active: Bool? in [true, false, nil] {
    #expect(RecordingChip(phase: .paused(start), streaming: active) == .paused)
    #expect(RecordingChip(phase: .failed, streaming: active) == .hidden)
    #expect(RecordingChip(phase: .idle, streaming: active) == .hidden)
  }
  #expect(CapturePhase.paused(start).elapsed(at: start.addingTimeInterval(4)) == 4)
  room.begin(UUID())
  room.update(scan, streaming: true, scene: scene)
  #expect(room.streaming == nil && room.liveScene == nil)
}

@Test func timelineTimesHandleInvalidCaptureMetadata() {
  #expect(CapturePhase.time(102.8) == "01:42")
  #expect(CapturePhase.time(-3) == "00:00")
  #expect(CapturePhase.time(.nan) == "—")
  #expect(CapturePhase.time(.greatestFiniteMagnitude) == "—")
}

@Test func buildDefaultsKeepOfflineFastAvailableAndUseOneEstimate() throws {
  let id = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: id))
  defer { defaults.removePersistentDomain(forName: id) }
  #expect(ScanPreferences.build(in: defaults) == ScanBuild())
  #expect(!ScanPreferences.enabled(ScanPreferences.phonePhotos, in: defaults))
  defaults.set(true, forKey: ScanPreferences.phonePhotos)
  #expect(ScanPreferences.enabled(ScanPreferences.phonePhotos, in: defaults))
  #expect(ScanPreferences.enabled(ScanPreferences.stream, in: defaults))
  #expect(!ScanPreferences.enabled(ScanPreferences.fastLiveDetail, in: defaults))
  defaults.set(true, forKey: ScanPreferences.fastLiveDetail)
  #expect(ScanPreferences.enabled(ScanPreferences.fastLiveDetail, in: defaults))
  defaults.set(false, forKey: ScanPreferences.stream)
  #expect(!ScanPreferences.enabled(ScanPreferences.stream, in: defaults))
  defaults.set("high", forKey: ScanPreferences.quality)
  defaults.set(true, forKey: ScanPreferences.improve)
  #expect(ScanPreferences.build(in: defaults) == ScanBuild(quality: .high, keepImproving: true))
  #expect(ScanQuality.allCases.map(\.minutes) == [2, 8, 25])
  #expect(ScanQuality.high.remaining(fraction: 0.5) == "4:00")
  #expect(ScanQuality.fast.remaining(fraction: 0.5, seconds: 14) == "0:14")
}

@Test func recordingBoardsRequireTheYardReplay() {
  let flags = ["-uiTestPlace", "-uiTestReconnecting", "-uiTestBuilding"]
  for prefix in [[], ["-uiTestFixture", "production-providers"]] {
    let mode = LaunchMode(arguments: prefix + flags)
    #expect(!mode.showPlace && !mode.reconnecting && !mode.showBuild && mode.fixtureSeconds == 0)
  }
  let mode = LaunchMode(arguments: ["-uiTestFixture", "yard-small"] + flags)
  #expect(mode.showPlace && mode.reconnecting && mode.showBuild)
}

@Test func galleryShowsOnlyRealReconstructionProgress() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let capture = LocalCapture(directory: root.appendingPathComponent("Captures/scan"), upload: nil)
  #expect(BuildState(capture: CaptureRow(capture), job: nil) == .pending)
  try ScanVisit(sceneID: UUID(), quality: .high).save(capture.directory)
  let row = CaptureRow(capture)
  #expect(BuildState(capture: row, job: nil) == .running(0))
  var job = ModelJob(id: row.id, engine: .area, startedAt: "", output: "")
  job.phase = .running
  job.progress = 0.46
  #expect(BuildState(capture: row, job: job).progress == 0.46)
  job.phase = .failed
  #expect(BuildState(capture: row, job: job) == .failed)
  job.phase = .ready
  #expect(BuildState(capture: row, job: job) == .ready)
}

@Test func storageOnlyCountsScanFiles() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  for name in ["Captures", "ScanData", "Uploads", "Other"] {
    let path = root.appendingPathComponent(name + "/example")
    try FileManager.default.createDirectory(at: path, withIntermediateDirectories: true)
    try Data([1, 2]).write(to: path.appendingPathComponent("data"))
  }
  #expect(ScanStorage.bytes(at: root) == 6)
}

#if DEBUG
  @Test @MainActor func boardStopStoresWhileChoosingWithoutPreparingOlderVisits() async throws {
    let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent()
    let source = ios.appendingPathComponent("Fixtures/bundles/yard-small/bundle")
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let latest = root.appendingPathComponent("Captures/latest")
    let details = CaptureDetails(siteName: "Living room", siteID: UUID(), duration: 42)
    let room = UUID()
    let saved = try await FixtureCaptureRecording.stop(source: source, destination: latest,
      details: details, room: room)
    let capture = LocalCapture(directory: saved, upload: nil)
    try #require(capture.canTrainSplat)
    var flow = ScanFlow()
    flow.stop()
    let queue = CaptureUploadQueue(fixtureAPI: InProcessFixtureCaptureAPI())
    #expect(queue.presentation(for: capture, backgrounded: false).phase != .stored)
    await queue.enqueue(capture)
    #expect(queue.states[capture.id]?.uploadComplete == true)
    #expect(queue.presentation(for: capture, backgrounded: false).phase == .stored)
    #expect(flow.phase == .choosing)
    let visit = try #require(ScanVisit.read(saved))
    #expect(visit.sceneID == room && visit.quality == nil)
    // Count work on the Stop path, independent of disk and simulator speed.
    let scans = try LocalCapture.list(at: latest.deletingLastPathComponent())
    #expect(scans.count == 1)
  }

  @Test @MainActor func boardFixtureHasMultipleVisitsAndSeparatePlaces() async throws {
    let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().deletingLastPathComponent()
    let source = ios.appendingPathComponent("Fixtures/bundles/yard-small/bundle")
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let latest = root.appendingPathComponent("Captures/latest")
    let details = CaptureDetails(siteName: "Living room", siteID: UUID(), duration: 102)
    let board = FixtureCaptureRecording.BoardHistory()
    // The preview task restarts on scene activation. Seed just one set of visits.
    for _ in 0..<2 {
      board.prepare(source: source, root: latest.deletingLastPathComponent(), siteID: details.siteID)
    }
    _ = try await FixtureCaptureRecording.stop(source: source, destination: latest, details: details, room: board.room)
    try await board.waitUntilReady()
    let places = ScanPlace.grouped(try LocalCapture.list(at: latest.deletingLastPathComponent()).map(CaptureRow.init))
    #expect(places.map(\.name) == ["Living room", "Back garden", "Garage", "Workshop"])
    #expect(places.map { $0.scans.count } == [6, 3, 1, 2])
    #expect(places.first?.latest?.id == "latest")
    var room = try #require(places.first)
    #expect(room.olderBuilds.count == 5)
    var older = try #require(room.olderBuilds.first)
    older.remote = try await InProcessFixtureCaptureAPI.shared.status(older.local)
    room.refreshOlder(older)
    #expect(room.olderBuilds.count == 4)
    #expect(room.scans[1].cloudReady)
    #expect(room.latest?.id == "latest")
  }
#endif

@Test func phoneHistoryMergesLocalAndServerOnlyVisitsWithoutInventingFiles() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let local = UUID(), scene = UUID(), other = UUID(), legacy = UUID(), cloud = UUID()
  let folder = root.appendingPathComponent("Captures/" + local.uuidString.lowercased())
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  let row = CaptureRow(LocalCapture(directory: folder, upload: nil))
  let date = Date(timeIntervalSince1970: 1_800_000_000)
  let visits = [
    PhoneScan(scanId: local, placeId: scene, name: "Shed", startedAt: date),
    PhoneScan(scanId: other, placeId: scene, name: "Shed", startedAt: date),
    PhoneScan(scanId: legacy, placeId: legacy, name: "Barn", startedAt: date),
    PhoneScan(captureId: cloud, startedAt: date),
  ]
  let places = ScanPlace.grouped([row], history: visits + visits)
  #expect(places.count == 3)
  let shed = try #require(places.first { $0.id == .scene(scene) })
  #expect(shed.scans.map(\.id) == [row.id])
  #expect(shed.timeline.count == 2)
  #expect(shed.target.sceneID == scene)
  let barn = try #require(places.first { $0.id == .scene(legacy) })
  #expect(barn.scans.isEmpty && barn.target.sceneID == legacy)
  #expect(places.filter { $0.target.sceneID == nil }.count == 1)
  #expect(try FileManager.default.contentsOfDirectory(atPath: folder.deletingLastPathComponent().path).count == 1)
}

// Past scans stay visible at a cold launch or offline: the last device history is
// cached per API origin and merged with local rows without duplicates.
@Test func cachedPhoneHistoryMergesWithLocalRowsOnce() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let config = ServiceConfiguration(baseURL: URL(string: "https://api.example.invalid"), writeToken: "k")
  let other = ServiceConfiguration(baseURL: URL(string: "https://staging.example.invalid"), writeToken: "k")
  let local = UUID(), scene = UUID(), cloud = UUID()
  let date = Date(timeIntervalSince1970: 1_800_000_000)
  let visits = [
    PhoneScan(scanId: local, placeId: scene, name: "Shed", startedAt: date),
    PhoneScan(scanId: cloud, placeId: scene, name: "Shed", startedAt: date - 86400),
  ]
  PhoneHistoryCache.save(visits, in: root, for: config)
  #expect(PhoneHistoryCache.load(in: root, for: other).isEmpty)
  let cached = PhoneHistoryCache.load(in: root, for: config)
  #expect(cached.map(\.scanId) == visits.map(\.scanId))
  let folder = root.appendingPathComponent("Captures/" + local.uuidString.lowercased())
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  let places = ScanPlace.grouped([CaptureRow(LocalCapture(directory: folder, upload: nil))],
    history: cached + cached)
  let shed = try #require(places.first { $0.id == .scene(scene) })
  #expect(places.count == 1)
  #expect(shed.scans.count == 1 && shed.timeline.count == 2)
}
