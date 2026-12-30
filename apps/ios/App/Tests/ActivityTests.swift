import Foundation
import Testing
@testable import AppSupport

private let anchor = Date(timeIntervalSince1970: 1_798_761_600)

@Test func activityBinsNeverSmoothOrDuplicateAnEvent() {
  let window = ActivityScale(now: anchor)
  #expect(window.histogram([], width: 12) == [0, 0, 0, 0])
  #expect(window.histogram([window.last], width: 12) == [0, 0, 0, 1])
  let events = [window.first - 1, window.first, window.time(0.25), window.time(0.25),
    window.time(0.999), window.last, window.last + 1]
  #expect(window.histogram(events, width: 12) == [1, 2, 0, 2])
  #expect(window.histogram(events, width: 0) == [5])
  #expect(window.hit(23, width: 100, starts: [window.time(0.25)]) == window.time(0.25))
  #expect(window.hit(50, width: 100, starts: [window.time(0.1)]) == window.time(0.5))
  #expect(window.hit(100, width: 100, starts: []) == window.last)
}

@Test func calendarTicksLandOnMidnightAndRespectBothClockChanges() throws {
  var calendar = Calendar(identifier: .gregorian)
  calendar.timeZone = try #require(TimeZone(identifier: "America/Los_Angeles"))
  for (month, day, hours) in [(3, 8, 23), (11, 1, 25)] {
    let start = try #require(calendar.date(from: DateComponents(year: 2026, month: month, day: day)))
    let end = try #require(calendar.date(byAdding: .day, value: 1, to: start))
    var scale = ActivityScale(now: end, calendar: calendar)
    scale.set(start: start.timeIntervalSince1970, duration: end.timeIntervalSince(start))
    let ticks = scale.ticks(width: 1400, calendar: calendar)
    #expect(ticks.count == hours + 1)
    #expect(ticks.first?.midnight == true && ticks.last?.midnight == true)
    #expect(zip(ticks, ticks.dropFirst()).allSatisfy { $1.id - $0.id == 3600 })
    scale.fit()
    #expect(scale.first == scale.lower && scale.last == scale.upper)
    #expect(scale.ticks(width: 360, calendar: calendar).allSatisfy { $0.midnight })
  }
}

@Test @MainActor func pinchPanRangeAndPlaybackKeepTheirOwnAnchors() {
  let state = ActivityPlayback(now: anchor)
  state.fit()
  let middle = state.scale.time(0.5)
  state.magnify(1e9, anchor: 0.5)
  #expect(state.scale.span == 6 && state.scale.time(0.5) == middle)
  state.endInteraction()
  state.drag(start: 50, y: 80, x: 100, width: 100, starts: [], activity: true)
  state.finishDrag(start: 50, x: 100, width: 100, starts: [])
  #expect(state.scale.last == middle && state.cursor == nil)
  state.fit()
  let year = state.scale.span
  state.drag(start: 25, y: 35, x: 75, width: 100, starts: [], activity: true)
  state.finishDrag(start: 25, x: 75, width: 100, starts: [])
  #expect(state.scale.span == year / 2 && state.cursor == middle)
  state.live(now: anchor)
  state.toggle(starts: [state.scale.last - 1])
  #expect(state.playing)
  state.advance(1)
  #expect(!state.playing && state.cursor == nil)
}

@Test @MainActor func timelineUsesEachVisitAndEventOnceAndKeepsMissingRowsOut() throws {
  let scene = UUID(), scan = UUID(), camera = UUID(), alias = UUID(), event = UUID()
  let local = CaptureRow(LocalCapture(directory: FileManager.default.temporaryDirectory
    .appendingPathComponent(scan.uuidString), upload: nil))
  let place = ScanPlace(id: .scene(scene), scans: [local])
  let snapshot = try PlaceFeed.decode(PlaceSnapshot.self, Data("""
    {"scene":{"id":"\(scene)"},"sensors":[
    {"id":"\(camera)","name":"Table","kind":"rtsp","aliases":["\(alias)"]},
    {"id":"\(UUID())","name":"Door","kind":"camera"}],"elements":[],
    "scans":[{"id":"\(scan)","startedAt":"2026-12-20T00:00:00Z"},
    {"id":"\(UUID())","startedAt":"2026-12-25T00:00:00Z"}],"events":[
    {"id":"\(event)","kind":"lost","time":"2026-12-26T00:00:00Z","payload":{"evidenceRefs":["\(alias):10"]}},
    {"id":"\(event)","kind":"lost","time":"2026-12-26T00:00:00Z","payload":{}},
    {"id":"\(UUID())","kind":"alert","time":"2026-12-26T00:00:00Z","payload":{}},
    {"id":"\(UUID())","kind":"alert","time":"2026-12-26T00:00:00Z","payload":{"alertId":"x","label":"Bell"}},
    {"id":"\(UUID())","kind":"arrived","time":"2026-12-26T00:00:01Z","payload":{"label":"box"}},
    {"id":"\(UUID())","kind":"relocalized","time":"2026-12-26T00:00:01Z","payload":{}}]}
    """.utf8))
  let data = ActivityData(place: place, snapshot: snapshot, now: anchor)
  #expect(data.visits.count == 2)
  let first = try #require(data.visits.first)
  let second = try #require(data.visits.last)
  #expect(data.visit(at: first.start - 1) == nil)
  #expect(data.visit(at: second.start - 1)?.local == local.id)
  #expect(data.visit(at: second.start) == second)
  #expect(data.events.count == 3 && data.events.last?.text == "Box added")
  #expect(data.lanes.map(\.id) == [.scans, .camera(camera), .people, .changes, .alerts])
  let clock = ActivityPlayback(now: anchor)
  clock.move(.alerts, by: -1, in: data)
  #expect(clock.rows(data).last?.id == .changes)
  var swap = ActivitySwap()
  swap.request(first)
  swap.ready(first)
  swap.request(second)
  #expect(swap.mounted == [first, second])
  swap.request(first)
  swap.ready(second)
  #expect(swap.mounted == [first])
  swap.request(nil)
  #expect(swap.mounted.isEmpty)
}

@Test func historicalMeshesMustBelongToTheScanAndBeValidAtTheCursor() async throws {
  let scan = UUID()
  let feed = try #require(PlaceFeed(place: .scene(UUID()), configuration: ServiceConfiguration(
    baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)))
  let history = try await feed.history(at: anchor, using: FeedServer(body: Data("""
    {"end":"2027-01-02T00:00:00Z","elements":[
    {"id":"mesh","class":"mesh-lod","layer":"real","lod":0,"version":8,"evidenceRefs":["","\(scan)"],
    "createdAt":"2026-12-31T00:00:00Z","supersededAt":"2027-01-02T00:00:00Z"}]}
    """.utf8), suffix: "/history"))
  #expect(history.contains(anchor))
  #expect(history.version(scan: scan, at: anchor) == 8)
  #expect(history.version(scan: UUID(), at: anchor) == nil)
  #expect(history.version(scan: scan, at: anchor.addingTimeInterval(-172800)) == nil)
  #expect(history.version(scan: scan, at: anchor.addingTimeInterval(86400)) == nil)
  #expect(feed.mesh(version: 8).url?.path.hasSuffix("/previews/8") == true)
  let spans = try await feed.activity(ActivityScale(now: anchor), using: FeedServer(
    body: Data(#"{"sensors":[]}"#.utf8), suffix: "/activity"))
  #expect(spans.sensors.isEmpty)
  let rules = try await feed.alerts(using: FeedServer(
    body: Data(#"{"available":true,"alerts":[]}"#.utf8), suffix: "/alerts"))
  #expect(rules.available)
}

@Test @MainActor func offlineTimelineEndsAtTheLastVisitAndSheetReturnsToActivity() throws {
  let scene = UUID()
  let earlier = anchor.addingTimeInterval(-90 * 86400)
  let record = PhoneScan(scanId: UUID(), placeId: scene, startedAt: earlier)
  let place = try #require(ScanPlace.grouped([], history: [record]).first)
  let data = ActivityData(place: place, now: anchor)
  #expect(data.end(now: anchor, live: false) == earlier)
  #expect(data.end(now: anchor, live: true) == anchor)
  let clock = ActivityPlayback(now: anchor)
  clock.toggleRow(.scans)
  #expect(clock.visibleRows(data).isEmpty)
  clock.toggleRow(.scans)
  #expect(clock.visibleRows(data).map(\.name) == ["Scans"])
  clock.overview(at: 0)
  #expect(clock.scale.last < clock.scale.upper)
  clock.reveal()
  #expect(clock.scale.last == clock.scale.upper)
  var route = PlaceRoute()
  route.panel = .timeOptions
  #expect(route.sheetOpen)
  route.dismissSheet()
  #expect(!route.sheetOpen && route.panel == .activity)
}

#if DEBUG
  @Test func workshopShowsRealTimelineControlsWithOnlyFixtureInputs() throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let rooms = try PlaceBoards.rooms(in: root.appendingPathComponent("Captures"))
    let workshop = try #require(rooms.first { $0.scans.count > 1 })
    let snapshot = try #require(PlaceBoards.snapshot(workshop, camera: UUID()))
    let data = ActivityData(place: workshop, snapshot: snapshot)
    #expect(data.simulated && data.events.count == 18)
    #expect(data.visits.count == 2 && data.visits.first?.local == workshop.scans.last?.id)
    #expect(data.lanes.map(\.name) == ["Scans", "Shelf", "People", "Changes", "Alerts"])
  }
#endif

@Test func compactActivityNeedsDataAndKeepsScansClearOfTheCursor() throws {
  let empty = ScanPlace(id: .scene(UUID()), scans: [])
  #expect(!ActivityData(place: empty, now: anchor).hasActivity)
  let scale = ActivityScale(now: anchor)
  let bar = try #require(scale.scanBar(scale.last...scale.last, width: 300, compact: true))
  #expect(bar.upperBound <= 297 && bar.upperBound - bar.lowerBound >= 7)
  #expect(scale.scanBar(scale.first...scale.first, width: 300, compact: false)?.lowerBound == 0)
  #expect(scale.scanBar((scale.first - 2)...(scale.first - 1), width: 300, compact: true) == nil)
  let next = PhoneScan(scanId: UUID(), placeId: UUID(), startedAt: anchor.addingTimeInterval(10))
  let future = try #require(ScanPlace.grouped([], history: [next]).first)
  #expect(!ActivityData(place: future, now: anchor).hasActivity)
}

#if DEBUG
  @Test func singleScanBoardsUseTheFixtureClock() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let rooms = try PlaceBoards.rooms(in: folder.appendingPathComponent("Captures"))
    let frozen = try #require(rooms.flatMap(\.scans).map(\.date).min()).addingTimeInterval(-86400)
    for room in rooms where room.scans.count == 1 {
      let data = ActivityData(place: room, now: frozen, fixture: true)
      #expect(data.hasActivity && data.visits.count == 1)
      #expect(data.visits.first?.start == frozen.timeIntervalSince1970)
    }
  }
#endif
