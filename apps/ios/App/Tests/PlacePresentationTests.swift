import LiveSplat
import Networking
import Foundation
import Testing
@testable import AppSupport

#if DEBUG
  @Test func placeBoardsCoverTheRealStatusAndMeshPaths() throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let places = try PlaceBoards.rooms(in: root.appendingPathComponent("Captures"))
    #expect(places.first?.timeline.isEmpty == true)
    #expect(places.last?.server.first?.simulated == true)
    let statuses = places.compactMap(\.latest).map { row in
      PlaceStatus.scan(row, job: nil, upload: UploadPresentation(row.local.upload, starting: false, waiting: false))
    }
    #expect(statuses == [
      PlaceStatus("Not uploaded"), PlaceStatus("Uploading", 0.5), PlaceStatus("Building"),
      PlaceStatus("Failed"), PlaceStatus("Ready"), PlaceStatus("Offline"),
      PlaceStatus("Incomplete"), PlaceStatus("Ready"),
    ])
    let workshop = try #require(places.first { $0.scans.count == 2 })
    let old = workshop.scans[1]
    #expect(workshop.canvas(selected: nil, available: { $0.id == old.id })?.id == old.id)
    #expect(workshop.canvas(selected: old.id, available: { _ in true })?.id == old.id)
    #expect(FileManager.default.fileExists(atPath: ScanSidecars(capture: old.local.directory).meshURL.path))
    var route = PlaceRoute()
    route.open(workshop)
    route.showScans(workshop)
    #expect(route.sheetOpen && route.scanID != old.id)
    route.open(workshop, scan: old.id)
    #expect(!route.sheetOpen && route.scanID == old.id && route.placeID == workshop.id)
    route.panel = .more
    route.panel = .scans
    route.panel = .actions(old.id)
    route.reconcile([ScanPlace(id: workshop.id, scans: [workshop.scans[0]])])
    #expect(route.scanID == workshop.latest?.id && route.panel == nil)
    route.reconcile([])
    #expect(route.placeID == nil)
  }
#endif

@Test func aHistoryMergeFollowsTheSelectedScanWithoutInventingBuildProgress() throws {
  let id = UUID(), place = UUID()
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(id.uuidString)
  var row = CaptureRow(LocalCapture(directory: directory, upload: nil))
  row.visit = ScanVisit(sceneID: nil, quality: .max)
  let paused = UploadPresentation(nil, starting: false, waiting: true)
  #expect(PlaceStatus.scan(row, job: nil, upload: paused) == PlaceStatus("Not uploaded"))
  #expect(PlaceStatus.scan(row, job: nil, upload: paused, issue: "Sign in").word == "Sign in")
  #expect(PlaceStatus.scan(row, job: nil, upload: paused, issue: "Location needed").word == "Select site")
  #expect(PlaceStatus("Building", .nan).fraction == nil)
  var route = PlaceRoute()
  let local = try #require(ScanPlace.grouped([row]).first)
  route.open(local)
  route.panel = .actions(row.id)
  let history = [PhoneScan(scanId: id, placeId: place, startedAt: Date())]
  route.reconcile(ScanPlace.grouped([row], history: history))
  #expect(route.placeID == .scene(place) && route.panel == .actions(row.id))
  route.open(local)
  #expect(route.panel == nil)
}

@Test @MainActor func viewerPrefersReadyResultsAndKeepsExplicitLayersWhileAvailable() {
  let controls = PlaceViewer()
  #expect(controls.layer(available: [.mesh, .phone, .splat, .cloud]) == .cloud)
  #expect(!controls.moved)
  controls.didMove()
  #expect(controls.moved)
  controls.centre()
  #expect(!controls.moved && controls.focus == 1)
  controls.cutaway = false
  controls.retry = 2
  controls.select(.phone)
  #expect(controls.layer(available: [.mesh, .phone, .cloud]) == .phone)
  #expect(!controls.cutaway && controls.retry == 0)
  #expect(controls.layer(available: [.mesh]) == .mesh)
}

@Test func scanOperationsAreExclusiveAndIgnoreStaleDismissals() {
  var operation = ScanOperation()
  operation.set(.delete, presented: true)
  operation.set(.training, presented: true)
  operation.set(.delete, presented: false)
  #expect(operation.active == .training)
  operation.set(.training, presented: false)
  #expect(operation.active == nil)
}

@Test func placeCaptionsChooseOneStatusAndOnlyDateKnownResults() {
  let today = Date(timeIntervalSinceReferenceDate: 864_000)
  let ready = PlaceStatus("Ready")
  #expect(ready.title(date: nil, now: today) == "Ready")
  #expect(ready.title(date: .distantPast, now: today) == "Ready")
  #expect(ready.title(date: today, now: today) == "Today")
  #expect(ready.title(date: today.addingTimeInterval(-172_800), now: today) == "2 days ago")
  let build = PlaceStatus("Building", 0.75)
  #expect(build.title(date: today, now: today) == "Building 75%")
  let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  let newest = CaptureRow(LocalCapture(directory: directory.appendingPathComponent("new"), upload: nil))
  let older = CaptureRow(LocalCapture(directory: directory.appendingPathComponent("old"), upload: nil))
  let place = ScanPlace(id: .scene(UUID()), scans: [newest, older])
  #expect(place.caption(newest) { $0.id == newest.id ? ready : build } == build)
  let failed = PlaceStatus("Failed")
  #expect(place.caption(newest) { $0.id == newest.id ? failed : build } == failed)
}

@Test func historyIssuesDistinguishNetworkAccountAndServer() {
  #expect(HistoryIssue(URLError(.notConnectedToInternet)) == .offline)
  #expect(HistoryIssue(URLError(.networkConnectionLost)) == .offline)
  #expect(HistoryIssue(URLError(.userAuthenticationRequired)) == .signIn)
  #expect(HistoryIssue(APIError.httpStatus(401)) == .signIn)
  #expect(HistoryIssue(APIError.httpStatus(500)) == .retry)
  #expect(HistoryIssue(URLError(.cannotParseResponse)) == .retry)
  #expect(HistoryIssue(APIError.invalidResponse) == .retry)
  #expect(HistoryIssue(DecodingError.dataCorrupted(.init(codingPath: [], debugDescription: ""))) == .retry)
}

@Test @MainActor func localViewerRetryIsIndependentOfSignIn() {
  let viewer = PlaceViewer()
  #expect(!viewer.needsRetry(issue: .signIn, offline: false, unavailable: true))
  viewer.failed = true
  #expect(viewer.needsRetry(issue: .signIn, offline: false, unavailable: false))
  viewer.failed = false
  #expect(viewer.needsRetry(issue: .retry, offline: false, unavailable: false))
  #expect(viewer.needsRetry(issue: nil, offline: true, unavailable: false))
}

@Test func cameraCaptionsUseTheLocalDayAndSkipGenericTypes() throws {
  let now = Date(timeIntervalSince1970: 1_767_225_600)
  let picture = CameraPicture(id: UUID(), name: "Shelf", date: now, version: 1, turns: 0, simulated: true)
  #expect(picture.caption(now: now, large: false) == now.formatted(date: .omitted, time: .shortened))
  let short = now.formatted(date: .omitted, time: .shortened)
  #expect(picture.caption(now: now, large: true) == now.placeDay(now: now) + ", " + short)
  #expect(picture.caption(now: now.addingTimeInterval(86400), large: false) ==
    now.placeDay(now: now.addingTimeInterval(86400)) + ", " + short)
  #expect(PlaceSnapshot.Sensor(id: UUID(), name: "Shelf", kind: "Camera").typeLabel == nil)
  #expect(PlaceSnapshot.Sensor(id: UUID(), name: "Shelf", kind: "rtsp").typeLabel == "rtsp")
  #expect(PlaceStatus.storage(0) == "0 KB")
  #expect(PlaceStatus.storage(1024) == ByteCountFormatter.string(fromByteCount: 1024, countStyle: .file))
}

@Test func galleryPreviewAllowsEveryReadableMeshForReduction() {
  #expect(ScanPreviewGeometry.readableSize(4096))
  #expect(ScanPreviewGeometry.readableSize(2_097_153))
  #expect(!ScanPreviewGeometry.readableSize(ScanMesh.maximumEncodedBytes + 1))
  #expect(!ScanPreviewGeometry.readableSize(nil))
}

@Test func placeAndExpertDatesKeepLocalTimeAndOnlyNeededFields() throws {
  let now = try #require(Calendar.current.date(from: DateComponents(year: 2026, month: 6, day: 15, hour: 12)))
  let earlier = now.addingTimeInterval(-3 * 86400)
  let older = now.addingTimeInterval(-365 * 86400)
  let cloud = PlaceStatus("Cloud")
  #expect(cloud.title(date: now, now: now) == "Today")
  #expect(cloud.title(date: earlier, now: now) == earlier.formatted(.dateTime.month(.abbreviated).day()))
  #expect(cloud.title(date: older, now: now) == older.formatted(.dateTime.year().month(.abbreviated).day()))
  #expect(cloud.title(date: nil, now: now).isEmpty)
  let day = earlier.formatted(.dateTime.month(.abbreviated).day())
  let short = earlier.formatted(date: .omitted, time: .shortened)
  let precise = earlier.formatted(date: .omitted, time: .standard)
  #expect(earlier.placeTimestamp(now: now) == day + ", " + short)
  #expect(older.placeTimestamp(now: now) == older.formatted(.dateTime.year().month(.abbreviated).day()) + ", "
    + older.formatted(date: .omitted, time: .shortened))
  for section in [ExpertTab.camera, .scan, .events] {
    #expect(section.timestamp(earlier, now: now) == day + ", " + short)
  }
  #expect(ExpertTab.time.timestamp(earlier, now: now) == day + ", " + precise)
  #expect(ExpertTab.scan.timestamp(older, now: now).hasPrefix(cloud.title(date: older, now: now)))
}

@Test func placeViewportRefitsAndPreservesManualZoom() {
  var fit = PlaceFit()
  let tall = fit.update(distance: 0, aspect: 0.5, radius: 2, focal: 1.9)
  let small = fit.update(distance: tall, aspect: 1, radius: 2, focal: 1.9)
  #expect(small < tall)
  #expect(fit.update(distance: small / 2, aspect: 1, radius: 2, focal: 1.9) == small / 2)
  let back = fit.update(distance: small / 2, aspect: 0.5, radius: 2, focal: 1.9)
  #expect(abs(back - tall / 2) <= tall.ulp)
}

@Test func galleryPromotesLiveThenRecentScansAndLeavesEmptyPlacesLast() throws {
  let now = Date()
  func room(_ age: Double) throws -> ScanPlace {
    let visit = PhoneScan(scanId: UUID(), placeId: UUID(), name: "Room", startedAt: now.addingTimeInterval(-age))
    return try #require(ScanPlace.grouped([], history: [visit]).first)
  }
  let empty = ScanPlace(id: .single("empty"), scans: [])
  let recent = try room(10), older = try room(20)
  let tiles = [empty, older, recent]
  #expect(empty.displayName == "New place")
  #expect(recent.displayName == "Room")
  let visit = PhoneScan(scanId: UUID(), placeId: UUID(), name: "iPhone scan", startedAt: now)
  let unnamed = try #require(ScanPlace.grouped([], history: [visit]).first)
  #expect(unnamed.displayName == now.placeDay(now: LaunchMode.current.date()))
  #expect(ScanPlace.galleryOrder(tiles, live: { _ in false }).map(\.id) == [recent.id, older.id, empty.id])
  #expect(ScanPlace.galleryOrder(tiles, live: { $0.id == older.id }).map(\.id) == [older.id, recent.id, empty.id])
  #expect(ScanPlace.galleryOrder([empty], live: { _ in false }).first?.id == empty.id)
  #expect(ScanPlace.galleryOrder([], live: { _ in true }).isEmpty)
}

@Test func incompleteScanOnlyReadsNumberedStillsNewestFirst() {
  let files = ["still_00000011.jpg", "still_100.jpg", "still_00000002.jpg", "still_abcdefgh.jpg",
    "../still_99999999.jpg", "still_00000001.jpg.tmp", "still_00000000.jpg"]
  #expect(IncompleteMedia.stills(files) == ["still_00000011.jpg", "still_00000002.jpg", "still_00000000.jpg"])
  #expect(IncompleteMedia.stills(["frames.jsonl"]).isEmpty)
}

@Test @MainActor func roomOpensCutAwayAndKeepsTheWallChoiceAcrossLayers() {
  let viewer = PlaceViewer()
  #expect(viewer.cutaway)
  viewer.select(.cloud)
  viewer.cutaway = false
  viewer.select(.mesh)
  #expect(!viewer.cutaway)
  let mesh = ScanMesh(vertices: [SIMD3(-1, 0, 1), SIMD3(1, 0, 1), SIMD3(1, 2, 1)],
    faces: [.init(SIMD3(0, 1, 2), classification: 1)])
  let room = RoomCutaway(mesh: mesh)
  let eye = SIMD3<Float>(0, 1, 3)
  #expect(room.active(eye: eye, enabled: viewer.cutaway).isEmpty)
  viewer.cutaway.toggle()
  #expect(room.active(eye: eye, enabled: viewer.cutaway).count == 1)
  #expect(room.active(eye: .zero, enabled: viewer.cutaway).isEmpty)
}

@Test @MainActor func finishedLayerOpensWithoutLoadingAnUnrelatedMesh() {
  let viewer = PlaceViewer()
  for cutaway in [true, false] {
    viewer.cutaway = cutaway
    #expect(viewer.layer(available: [.mesh, .phone]) == .phone)
    #expect(viewer.layer(available: [.mesh, .phone, .splat]) == .splat)
    #expect(viewer.layer(available: [.mesh, .phone, .cloud]) == .cloud)
    #expect(viewer.choice == nil)
  }
  #expect(!PlaceViewer.Layer.phone.needsMesh(cloudFormat: nil))
  #expect(!PlaceViewer.Layer.cloud.needsMesh(cloudFormat: .model))
  #expect(!PlaceViewer.Layer.splat.needsMesh(cloudFormat: .splat))
  #expect(PlaceViewer.Layer.mesh.needsMesh(cloudFormat: .model))
  #expect(PlaceViewer.Layer.cloud.needsMesh(cloudFormat: .splat))
}

@Test @MainActor func texturedWallsRespectWindingAndLeaveTheOrbitAlone() {
  let viewer = PlaceViewer()
  viewer.didMove()
  let cloud = TexturedWalls(kind: .cloudGLB, determinants: [1, 0.125])
  #expect(cloud.canCut)
  #expect(cloud.faces(cutaway: viewer.cutaway) == .cullBack)
  viewer.cutaway = false
  #expect(cloud.faces(cutaway: viewer.cutaway) == .doubleSided)
  #expect(viewer.moved && viewer.focus == 0 && viewer.retry == 0)
  let phone = TexturedWalls(kind: .phoneUSDZ, determinants: [1])
  #expect(!phone.canCut)
  #expect(phone.faces(cutaway: true) == .doubleSided)
  #expect(phone.faces(cutaway: false) == .doubleSided)
  for values: [Float] in [[], [1, -1], [0], [.nan], [.infinity]] {
    let unknown = TexturedWalls(kind: .cloudGLB, determinants: values)
    #expect(!unknown.canCut)
    #expect(unknown.faces(cutaway: true) == .doubleSided)
    #expect(unknown.faces(cutaway: false) == .doubleSided)
  }
}
