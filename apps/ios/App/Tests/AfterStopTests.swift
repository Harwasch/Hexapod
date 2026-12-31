import Foundation
import LiveSplat
import Networking
import Synchronization
import Testing
import Upload
@testable import AppSupport

private func preview(_ step: String, share: Double? = nil, stage: String? = nil,
  fraction: Double? = nil) -> AfterStop {
  let server = ScanProgress(step: step, fraction: share, failedStep: nil, error: nil,
    stage: stage, stageFraction: fraction, improve: nil)
  return AfterStop(upload: UploadPresentation(nil, starting: true, waiting: false),
    started: true, offline: false, issue: nil, server: server)
}

@Test func afterStopUsesOnlyTheCurrentMeasurement() {
  #expect(preview("preparing").status.line == PlaceStatus("Preparing"))
  #expect(preview("uploading", share: 0.8).pathShare == 0.8)
  #expect(preview("uploading", share: 0.2).pathShare == 0.2)
  #expect(preview("uploading").status.line == PlaceStatus("Uploading"))
  #expect(preview("uploading", share: .infinity).pathShare == nil)
  let align = preview("aligning", share: 0.9, stage: "aligning", fraction: 0.39)
  #expect(align.litFrames(5) == 1)
  #expect(align.pathShare == nil && align.fill == nil)
  #expect(preview("aligning", share: 0.7, stage: "aligning").litFrames(5) == 0)
  for stage in ["first", "final"] {
    let build = preview("meshing", share: 0.9, stage: stage, fraction: 0.62)
    #expect(build.status.stage == (stage == "first" ? .first : .final))
    #expect(build.fill == 0.62)
    #expect(build.litFrames(5) == 0)
    #expect(preview("meshing", share: 0.9, stage: stage, fraction: 0.11).fill == 0.11)
    #expect(preview("meshing", share: 0.9, stage: stage).fill == nil)
    #expect(preview("meshing", stage: stage, fraction: -0.1).fill == nil)
  }
  #expect(preview("meshing", share: 0.3).fill == 0.3)
  #expect(preview("ready").status.line == PlaceStatus("Ready"))
  #expect(preview("ready", share: 1).status.line == PlaceStatus("Ready", 1))
  #expect(preview("failed", share: 1, stage: "first", fraction: 0.9).status.line == PlaceStatus("Failed"))
}

@Test func afterStopKeepsRecoveryActions() {
  for (issue, action) in [("Sign in", AfterStop.Action.signIn), ("Location needed", .pickPlace), ("Other", .retry)] {
    let state = AfterStop(upload: UploadPresentation(nil, starting: false, waiting: true),
      started: false, offline: false, issue: issue, server: nil)
    #expect(state.action == action)
    #expect(state.status.line == PlaceStatus("Paused"))
  }
  let upload = UploadPresentation(nil, starting: true, waiting: false)
  #expect(AfterStop(upload: upload, started: true, offline: true, issue: nil,
    server: nil).status.line == PlaceStatus("Waiting"))
  #expect(AfterStop(upload: upload, started: true, offline: false, issue: nil,
    server: nil, submissionFailed: true).status.failed)
  #expect(AfterStop(upload: upload, started: true, offline: false, issue: nil,
    server: nil).pathShare == nil)
}

@Test func afterStopDrawsOnlyWhenVisibleAndTurnsOnlyWhenAllowed() {
  #expect(AfterStop.surface(mesh: true, path: false) == .mesh)
  #expect(AfterStop.surface(mesh: true, path: true) == .mesh)
  #expect(AfterStop.surface(mesh: false, path: true) == .path)
  #expect(AfterStop.surface(mesh: false, path: false) == .thumbnail)
  for mask in 0..<128 {
    let drawing = AfterStop.drawing(active: mask & 1 == 0, covered: mask & 2 != 0,
      lowPower: mask & 4 != 0, hot: mask & 8 != 0, reduced: mask & 16 != 0,
      touched: mask & 32 != 0, busy: mask & 64 != 0)
    #expect(drawing == (mask & 3 != 0 ? .hidden : mask == 0 ? .turning : .still))
  }
}

@Test func afterStopSamplesOnlyRecordedPosesAndClipsTheLastSegment() {
  func line(_ i: Int, _ tracking: String = "normal") -> String {
    """
    {"timestamp":\(i),"index":\(i),"transform":[1,0,0,\(i),0,1,0,2,0,0,1,-1,0,0,0,1],"trackingState":"\(tracking)"}
    """
  }
  let log = [line(0), "broken", line(1, "limited"), line(2), line(4)].joined(separator: "\n")
  let path = ScanPath(log: Data(log.utf8))
  #expect(path.photos == [0, 1, 2])
  let projected = ScanPath.project(path.points.map(\.position), size: CGSize(width: 100, height: 200))
  #expect(projected.count == 3 && projected.allSatisfy { $0.x > 0 && $0.x < 100 && $0.y == 100 })
  #expect(path.fallback(after: 1.99, share: nil).isEmpty)
  #expect(path.fallback(after: 2, share: 0).isEmpty)
  #expect(path.fallback(after: 2, share: 0.25).last == SIMD3<Float>(1, 2, -1))
  #expect(path.fallback(after: 2, share: nil) == path.points.map(\.position))
  #expect(ScanPath(log: Data()).fallback(after: 3, share: nil).isEmpty)
  #expect(path.points.map(\.index) == [0, 2, 4])
  #expect(path.position(at: 0.25) == SIMD3<Float>(1, 2, -1))
  #expect(path.lastIndex(through: 0.25) == 0)
  #expect(path.lastIndex(through: 0) == -1)
  #expect(path.lastIndex(through: nil) == 2)
  let uneven = ScanPath(log: Data([line(0), line(1), line(10)].joined(separator: "\n").utf8))
  #expect(uneven.position(at: 0.5) == SIMD3<Float>(5, 2, -1))
  #expect(uneven.lastIndex(through: 0.5) == 1)
  let long = ScanPath(log: Data(((0...999).map { line($0) }.joined(separator: "\n") + "\n").utf8))
  #expect(long.points.count == ScanPath.limit)
  #expect(long.photos.count == 5)
  #expect(long.points.first?.index == 0 && long.points.last?.index == 999)
  #expect(ScanPath(log: Data()).position(at: 0) == nil)
}

@Test func afterStopReducesOnceOutsideTheScanAndRejectsStaleCache() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let directory = root.appendingPathComponent("captures/room")
  let cache = root.appendingPathComponent("cache")
  let files = ScanSidecars(capture: directory)
  try FileManager.default.createDirectory(at: files.directory, withIntermediateDirectories: true)
  let face = ScanMesh.Face(SIMD3(0, 1, 2), classification: 2)
  let mesh = ScanMesh(vertices: [.zero, SIMD3(1, 0, 0), SIMD3(0, 1, 0)],
    faces: Array(repeating: face, count: ScanPreviewGeometry.faceLimit + 1))
  let bytes = mesh.encoded()
  try bytes.write(to: files.meshURL)
  let reduced = try #require(ScanPreviewGeometry(directory: directory, cache: cache).mesh)
  #expect(reduced.vertices == mesh.vertices && reduced.faces == [face])
  #expect(try Data(contentsOf: files.meshURL) == bytes)
  let copies = try FileManager.default.contentsOfDirectory(at: cache.appendingPathComponent("ScanPreviews-v2"),
    includingPropertiesForKeys: nil)
  #expect(copies.count == 1)
  let copy = try #require(copies.first)
  #expect(try ScanMesh(data: Data(contentsOf: copy)) == reduced)
  try Data("bad".utf8).write(to: copy)
  #expect(ScanPreviewGeometry(directory: directory, cache: cache).mesh == reduced)
  try FileManager.default.removeItem(at: files.meshURL)
  #expect(ScanPreviewGeometry(directory: directory, cache: cache).mesh == nil)
  ScanPreviewGeometry.removePreviews(for: directory.lastPathComponent, cache: cache)
  #expect(!FileManager.default.fileExists(atPath: copy.path))
}

@Test func afterStopOnlyShowsThisScansPublishedVersions() async throws {
  let scene = UUID(), scan = UUID()
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)
  let feed = try #require(PlaceFeed(place: .scene(scene), configuration: config))
  func element(_ version: Int, _ id: UUID, extra: String = "", key: String = "room") -> String {
    """
    {"id":"\(key)","version":\(version),"layer":"real","class":"mesh-lod","lod":0,
     "createdAt":"2026-01-01T00:00:00Z","evidenceRefs":["phone","\(id)","job"\(extra)]}
    """
  }
  for revision in [1, 2] {
    let elements = [element(1, scan), element(revision, scan), element(4, UUID()),
      element(5, scan, extra: ",\"through:2\""), element(6, scan, key: "room:focus:1")]
    let transport = FeedServer(body: Data("[\(elements.joined(separator: ","))]".utf8), suffix: "/elements")
    let version = try await feed.builtVersion(scan: scan, using: transport)
    #expect(version == revision)
  }
}

@Test func afterStopRequiresAcknowledgementAndNeverOverridesAReading() throws {
  var stored = try UploadState(name: "Room", totalBytes: 100)
  stored.storedInCloud = true
  let upload = UploadPresentation(stored, starting: false, waiting: false)
  func state(_ server: ScanProgress?) -> AfterStop {
    AfterStop(upload: upload, started: true, offline: false, issue: nil, server: server)
  }
  #expect(state(nil).status.label == "Uploading 100%")
  #expect(state(ScanProgress(step: "uploading", fraction: nil, failedStep: nil,
    error: nil, improve: nil)).pathShare == nil)
  #if DEBUG
    var server: ScanProgress?
    for expected in ["Uploading 40%", "Aligning photos 60%", "First model 50%", "Final model", "Uploading 100%"] {
      server = StopBoard.next(server)
      #expect(state(server).status.label == expected)
    }
  #endif
}

@Test func afterStopReductionCapsUniqueFacesAndRemapsIndices() throws {
  var mesh = ScanMesh()
  for i in 0..<12 {
    let a = SIMD3<Float>(Float(i), 0, 0)
    mesh.append(ScanMesh(vertices: [a, a + SIMD3(0, 1, 0), a + SIMD3(0, 0, 1)],
      faces: [.init(SIMD3(0, 1, 2), classification: 1)]))
  }
  let copy = try #require(ScanPreviewGeometry.reduced(mesh, limit: 4))
  #expect(copy.faces.count == 4)
  #expect(copy.vertices.count <= 12)
  #expect(copy.faces.allSatisfy { $0.classification == 1 })
  #expect(try ScanMesh(data: copy.encoded()) == copy)
  #expect(ScanPreviewGeometry.reduced(ScanMesh()) == nil)
}

@Test func afterStopWaitsForLocalStorageBeforeFetchingModels() throws {
  var archive = try UploadState(name: "Room", totalBytes: 100)
  func publication(_ step: String, _ stage: String?) -> BuildStatus.Stage? {
    let remote = ScanProgress(step: step, fraction: 1, failedStep: nil, error: nil, stage: stage, improve: nil)
    return AfterStop(upload: UploadPresentation(archive, starting: true, waiting: false),
      started: true, offline: false, issue: nil, server: remote).publication
  }
  #expect(publication("meshing", "first") == nil)
  #expect(publication("meshing", "final") == nil)
  #expect(publication("ready", nil) == nil)
  archive.storedInCloud = true
  #expect(publication("aligning", "aligning") == nil)
  #expect(publication("meshing", "first") == .first)
  #expect(publication("meshing", "final") == .final)
  #expect(publication("ready", nil) == .ready)
  #expect(publication("failed", "final") == nil)
}

@Test func afterStopRemovesOnlyDeletedAndOrphanedPreviewFiles() throws {
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? fm.removeItem(at: root) }
  let captures = root.appendingPathComponent("Captures")
  let cache = root.appendingPathComponent("Caches")
  let folder = cache.appendingPathComponent("ScanPreviews-v2")
  let freed = captures.appendingPathComponent("room-1")
  try fm.createDirectory(at: folder, withIntermediateDirectories: true)
  try fm.createDirectory(at: freed, withIntermediateDirectories: true)
  try JSONEncoder().encode(StoredScan(captureID: UUID(), bytes: 100))
    .write(to: freed.appendingPathComponent(StoredScan.file))
  let orphan = UUID().uuidString + "-10-42.0.ply"
  let kept = ["room-1-10-42.0.ply", "room-1-10-42.0.png", "other.png", "other.ply", "room-10-42.0.txt"]
  for name in kept + [orphan, "room-10-42.0.png", "room-10-42.0.ply", "room-20-43.5.ply"] {
    try Data([1]).write(to: folder.appendingPathComponent(name))
  }
  ScanPreviewGeometry.removePreviews(for: "room", cache: cache)
  #expect(try fm.contentsOfDirectory(atPath: folder.path).sorted() == (kept + [orphan]).sorted())
  try Data([2]).write(to: folder.appendingPathComponent("missing-12-34.0.png"))
  ScanPreviewGeometry.removeOrphans(captures: captures, cache: cache)
  #expect(try fm.contentsOfDirectory(atPath: folder.path).sorted() == kept.sorted())
  #expect(StoredScan.read(freed) != nil)
}

@Test func afterStopKeepsThePosterUntilTheFirstFrame() {
  func cover(_ surface: AfterStop.Surface?, _ drawn: Bool, _ poster: Bool, _ reading: Bool = false) -> AfterStop.Cover {
    AfterStop.cover(surface: surface, drawn: drawn, poster: poster, reading: reading)
  }
  #expect(cover(nil, false, false) == .loading)
  #expect(cover(nil, false, true) == .picture)
  for surface in [AfterStop.Surface.mesh, .path] {
    #expect(cover(surface, false, true) == .picture)
    #expect(cover(surface, false, false) == .loading)
    #expect(cover(surface, true, true) == .none)
    #expect(cover(surface, true, false) == .none)
  }
  #expect(cover(.thumbnail, false, false, true) == .loading)
  #expect(cover(.thumbnail, false, true) == .picture)
  #expect(cover(.thumbnail, false, false) == .unavailable)
}

@Test func afterStopBoundsRetriesUntilLayoutOrVisibilityRestartsDrawing() {
  var retry = DrawRetry()
  var delays = [Int]()
  for _ in 0..<12 {
    if let delay = retry.delay { delays.append(delay) }
    retry.failed()
  }
  #expect(delays == [34, 68, 136, 272, 544])
  #expect(retry.delay == nil)
  #expect(AfterStop.cover(surface: .mesh, drawn: false, poster: true, reading: false) == .picture)
  retry.reset()
  #expect(retry.delay == 34)
}

@Test func pathSamplesNeedTheEntirePhotoAndAMarginInsideTheView() {
  let bounds = CGRect(x: 0, y: 0, width: 400, height: 800)
  for point in [CGPoint(x: 10, y: 510), CGPoint(x: 384, y: 400),
    CGPoint(x: 200, y: 13), CGPoint(x: 200, y: 787), CGPoint(x: -1, y: 200)] {
    #expect(!ScanPath.fits(point, in: bounds))
  }
  #expect(ScanPath.fits(CGPoint(x: 20, y: 16), in: bounds))
  #expect(ScanPath.fits(CGPoint(x: 380, y: 784), in: bounds))
  #expect(!ScanPath.fits(.zero, in: .zero))
  #expect(!ScanPath.fits(CGPoint(x: CGFloat.nan, y: 500), in: bounds))
}

@Test func galleryPreviewsFollowTheGridRegardlessOfCallbackOrder() {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  let places = (0..<8).map { index in
    let directory = root.appendingPathComponent(String(index))
    let row = CaptureRow(LocalCapture(directory: directory, upload: nil))
    return ScanPlace(id: .single(row.id), scans: [row])
  }
  let ids = places.map(\.id)
  let visible = Set(ids[1...5].reversed())
  #expect(GalleryRequest.ordered(places, visible: visible).map(\.id) == Array(ids.prefix(6)))
  #expect(GalleryRequest.ordered(places, visible: Set(ids.suffix(3))).map(\.id) == [ids[0]] + ids.suffix(3))
  #expect(GalleryRequest.ordered(places, visible: Set(ids)).map(\.id) == ids)
}

@Test func galleryKeepsAFixedAngleAndFitsTheWholeMesh() throws {
  for scale: Float in [0.01, 1, 200] {
    let low = SIMD3<Float>(-2, -1, -3) * scale
    let high = SIMD3<Float>(4, 2, 1) * scale
    let orbit = GalleryCamera.orbit([low, high])
    #expect(orbit.yaw == 0.45 && orbit.pitch == 0.45)
    #expect(orbit.center == (low + high) / 2)
    let radius = sqrt(Float(61)) * scale / 2
    #expect(orbit.distance >= radius * sqrt(1 + GalleryCamera.focal * GalleryCamera.focal))
  }
}

@Test func galleryDrawsOncePerVersionAndNeverRestoresADeletedPicture() async throws {
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? fm.removeItem(at: root) }
  let cache = root.appendingPathComponent("cache")
  let directory = root.appendingPathComponent("Captures/room-1")
  let next = root.appendingPathComponent("Captures/room-2")
  let files = ScanSidecars(capture: directory)
  let mesh = ScanMesh(vertices: [.zero, SIMD3(1, 0, 0), SIMD3(0, 1, 0)],
    faces: [.init(SIMD3(0, 1, 2), classification: 2)])
  for folder in [directory, next, files.directory, ScanSidecars(capture: next).directory] {
    try fm.createDirectory(at: folder, withIntermediateDirectories: true)
  }
  try mesh.encoded().write(to: files.meshURL)
  let queue = GalleryPreviews()
  let busy = await queue.picture([directory], cache: cache, canDraw: false) { _ in Data([0]) }
  #expect(busy == nil)
  let missing = await queue.picture([next], cache: cache) { _ in Data([0]) }
  #expect(missing == nil)
  let first = await queue.picture([next, directory], cache: cache) { _ in Data([1]) }
  #expect(first == Data([1]))
  let cached = await GalleryPreviews().picture([directory], cache: cache, canDraw: false) { _ in Data([2]) }
  #expect(cached == first)
  let folder = cache.appendingPathComponent("ScanPreviews-v2")
  let png = try #require(fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
    .first { $0.pathExtension == "png" })
  try fm.removeItem(at: png)
  let memory = await queue.picture([directory], cache: cache) { _ in Data([3]) }
  #expect(memory == first)
  try fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: 12345)], ofItemAtPath: files.meshURL.path)
  let changed = await queue.picture([directory], cache: cache) { _ in Data([4]) }
  #expect(changed == Data([4]))
  try mesh.encoded().write(to: ScanSidecars(capture: next).meshURL)
  let newer = await queue.picture([next, directory], cache: cache) { _ in Data([5]) }
  #expect(newer == Data([5]))
  let restored = await queue.picture([next], cache: cache) { _ in Data([6]) }
  #expect(restored == newer)
  try fm.removeItem(at: directory)
  ScanPreviewGeometry.removePreviews(for: "room-1", cache: cache)
  let gone = await queue.picture([directory], cache: cache) { _ in Data([6]) }
  #expect(gone == nil)
  #expect(try fm.contentsOfDirectory(atPath: folder.path).allSatisfy { $0.hasPrefix("room-2-") })
}

@Test func simultaneousGalleryRequestsShareOneDrawingAndDeletionWinsDuringDraw() async throws {
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? fm.removeItem(at: root) }
  let cache = root.appendingPathComponent("cache")
  let rooms = (0..<3).map { root.appendingPathComponent("Captures/test-\($0)") }
  let mesh = ScanMesh(vertices: [.zero, SIMD3(1, 0, 0), SIMD3(0, 1, 0)],
    faces: [.init(SIMD3(0, 1, 2), classification: 2)])
  for room in rooms {
    try fm.createDirectory(at: room, withIntermediateDirectories: true)
    let files = ScanSidecars(capture: room)
    try fm.createDirectory(at: files.directory, withIntermediateDirectories: true)
    try mesh.encoded().write(to: files.meshURL)
  }
  let queue = GalleryPreviews()
  final class DrawCounter: Sendable {
    let counts = Mutex((active: 0, peak: 0, total: 0))
  }
  let draws = DrawCounter()
  await withTaskGroup(of: Data?.self) { group in
    for index in 0..<4 {
      group.addTask {
        await queue.picture([rooms[index % 2]], cache: cache) { mesh in
          draws.counts.withLock {
            $0.active += 1
            $0.peak = max($0.active, $0.peak)
            $0.total += 1
          }
          defer { draws.counts.withLock { $0.active -= 1 } }
          return mesh.encoded()
        }
      }
    }
    for await bytes in group { #expect(bytes == mesh.encoded()) }
  }
  let counts = draws.counts.withLock { $0 }
  #expect(counts.peak == 1 && counts.total == 2)
  let room = rooms[2]
  let late = await queue.picture([room], cache: cache) { _ in
    try? ScanSidecars(capture: room).remove()
    try? FileManager.default.removeItem(at: room)
    ScanPreviewGeometry.removePreviews(for: room.lastPathComponent, cache: cache)
    return Data([7])
  }
  #expect(late == nil)
  let names = try fm.contentsOfDirectory(atPath: cache.appendingPathComponent("ScanPreviews-v2").path)
  #expect(!names.contains { $0.hasPrefix("test-2-") })
}
