import Foundation
import LiveLink
import Testing

@testable import AppSupport

@Test func placeMapKeepsOnlyTheLatestMapPerPlace() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let store = PlaceMapStore(root: root)
  let place = UUID(), other = UUID()
  #expect(store.load(place) == nil)
  let first = PlaceMapMeta(arSessionId: UUID(), scanId: UUID(), savedAt: Date(timeIntervalSince1970: 1))
  try store.save(Data([1, 2, 3]), meta: first, place: place)
  let second = PlaceMapMeta(arSessionId: first.arSessionId, scanId: UUID(), savedAt: Date(timeIntervalSince1970: 2))
  try store.save(Data(repeating: 7, count: 5000), meta: second, place: place)
  try store.save(Data([9]), meta: first, place: other)
  let loaded = try #require(store.load(place))
  #expect(loaded.meta == second)
  #expect(loaded.map == Data(repeating: 7, count: 5000))
  #expect(store.load(other)?.map == Data([9]))
  let files = try FileManager.default.contentsOfDirectory(atPath: root.path)
  #expect(files.sorted() == [place.uuidString + ".worldmap", other.uuidString + ".worldmap"].sorted())
  // A truncated file is ignored, never half-loaded.
  try Data([200, 0, 0, 0, 1]).write(to: root.appendingPathComponent(other.uuidString + ".worldmap"))
  #expect(store.load(other) == nil)
  #expect(throws: (any Error).self) { try store.save(Data(), meta: first, place: place) }
}

@Test func restoredSessionReusesItsIDAndReportsRelocalizationOnce() {
  let meta = PlaceMapMeta(arSessionId: UUID(), scanId: UUID(), savedAt: Date())
  var lineage = ARSessionLineage(place: UUID(), loaded: meta)
  #expect(lineage.sessionID == meta.arSessionId)
  #expect(!lineage.savesMap)
  let r1 = lineage.observe(.unavailable, at: Date())
  #expect(!r1)
  let r2 = lineage.observe(.relocalizing, at: Date())
  #expect(!r2)
  let when = Date(timeIntervalSince1970: 1_767_000_000)
  let r3 = lineage.observe(.normal, at: when)
  #expect(r3)
  #expect(lineage.relocalizedAt == when)
  #expect(lineage.savesMap)
  // Losing and regaining tracking counts a reset but never relocalizes twice.
  let r4 = lineage.observe(.limited, at: Date())
  #expect(!r4)
  let r5 = lineage.observe(.normal, at: Date())
  #expect(!r5)
  #expect(lineage.trackingResets == 1)
  let start = lineage.start
  #expect(start.arSessionId == meta.arSessionId)
  #expect(start.previousScanId == meta.scanId)
  #expect(start.relocalized == true && start.relocalizedAt == when)
  #expect(start.walkedM == nil)
}

@Test func freshSessionGetsANewIDAndAlwaysSavesItsMap() {
  let id = UUID()
  var lineage = ARSessionLineage(place: nil, loaded: nil, newID: id)
  #expect(lineage.sessionID == id)
  #expect(lineage.savesMap)
  _ = lineage.observe(.normal, at: Date())
  #expect(!lineage.relocalized)
  #expect(lineage.start == ScanSession(arSessionId: id))
}

@Test func pickerListsNearestPlacesFirstThenPlacesWithoutGPS() {
  let now = Date()
  func place(_ name: String, _ lat: Double?, _ lon: Double?, age: Double) -> PlacePickEntry {
    PlacePickEntry(id: UUID(), name: name, latitude: lat, longitude: lon,
      date: now.addingTimeInterval(-age), thumbnail: nil)
  }
  let barn = place("Barn", 45.001, -93.0, age: 10)
  let shed = place("Shed", 45.0001, -93.0, age: 100)
  let field = place("Field", 46, -93, age: 1)
  let attic = place("Attic", nil, nil, age: 5)
  let kitchen = place("Kitchen", nil, nil, age: 50)
  let near = PlacePickEntry.ordered([field, kitchen, barn, attic, shed], latitude: 45, longitude: -93)
  #expect(near.map(\.name) == ["Shed", "Barn", "Field", "Attic", "Kitchen"])
  // Without a fix: newest first.
  let recent = PlacePickEntry.ordered([field, kitchen, barn, attic, shed], latitude: nil, longitude: nil)
  #expect(recent.map(\.name) == ["Field", "Attic", "Barn", "Kitchen", "Shed"])
  #expect(abs((shed.metres(toLatitude: 45, longitude: -93) ?? 0) - 11.1) < 0.2)
  #expect(PlacePickEntry.ordered([field, barn], latitude: 45, longitude: -93, limit: 1).map(\.name) == ["Barn"])
}

@Test func aLoadedMapThatNeverRelocalizesIsDroppedAfterTenSeconds() {
  let meta = PlaceMapMeta(arSessionId: UUID(), scanId: UUID(), savedAt: Date())
  let place = UUID(), start = Date(timeIntervalSince1970: 1000)
  var lineage = ARSessionLineage(place: place, loaded: meta, loadedAt: start)
  _ = lineage.observe(.relocalizing, at: start)
  #expect(!lineage.abandonsMap(at: start.addingTimeInterval(9.9)))
  #expect(lineage.abandonsMap(at: start.addingTimeInterval(10)))
  // Limited tracking after the map loaded is still no relocalization.
  _ = lineage.observe(.limited, at: start.addingTimeInterval(11))
  #expect(lineage.abandonsMap(at: start.addingTimeInterval(12)))

  let fresh = lineage.withoutMap()
  #expect(fresh.sessionID != meta.arSessionId && fresh.loaded == nil && fresh.place == place)
  #expect(fresh.savesMap && !fresh.abandonsMap(at: start.addingTimeInterval(60)))
  #expect(fresh.start.previousScanId == nil && fresh.start.arSessionId == fresh.sessionID)
  #expect(fresh.start.trackingResets == lineage.trackingResets + 1)
  #expect(fresh.start.relocalized == nil && fresh.start.relocalizedAt == nil)

  // A map ARKit rejoined in time is kept.
  var joined = ARSessionLineage(place: place, loaded: meta, loadedAt: start)
  _ = joined.observe(.relocalizing, at: start)
  _ = joined.observe(.normal, at: start.addingTimeInterval(4))
  #expect(!joined.abandonsMap(at: start.addingTimeInterval(30)))
  #expect(joined.start.previousScanId == meta.scanId)
  // A session that never loaded a map has nothing to drop.
  #expect(!ARSessionLineage(place: place, loaded: nil).abandonsMap(at: .distantFuture))
}

@Test func recordDropsAMapNotYetRelocalizedAndNeverLater() {
  let meta = PlaceMapMeta(arSessionId: UUID(), scanId: UUID(), savedAt: Date())
  let place = UUID(), start = Date(timeIntervalSince1970: 1000)
  var waiting = ARSessionLineage(place: place, loaded: meta, loadedAt: start)
  _ = waiting.observe(.relocalizing, at: start)
  // Record at 3 s, before the 10 s timer: the map goes now, not mid-scan.
  #expect(waiting.atRecord(for: place) == .dropMap)
  let recorded = waiting.withoutMap()
  #expect(recorded.atRecord(for: place) == .keep && recorded.start.previousScanId == nil)

  var joined = ARSessionLineage(place: place, loaded: meta, loadedAt: start)
  _ = joined.observe(.relocalizing, at: start)
  _ = joined.observe(.normal, at: start.addingTimeInterval(2))
  #expect(joined.atRecord(for: place) == .keep)
  #expect(joined.start.relocalized == true && joined.start.previousScanId == meta.scanId)

  #expect(ARSessionLineage(place: place, loaded: nil).atRecord(for: place) == .keep)
  #expect(ARSessionLineage(place: nil, loaded: nil).atRecord(for: place) == .fresh)
  // Another place's map never carries into this scan, even once relocalized.
  #expect(ARSessionLineage(place: place, loaded: meta).atRecord(for: nil) == .dropMap)
  #expect(joined.atRecord(for: UUID()) == .dropMap)
}

@Test func recordWaitsForTheMapUntilFoundTimedOutOrTapped() {
  let meta = PlaceMapMeta(arSessionId: UUID(), scanId: UUID(), savedAt: Date())
  let place = UUID(), start = Date(timeIntervalSince1970: 1000)
  var lineage = ARSessionLineage(place: place, loaded: meta, loadedAt: start)
  _ = lineage.observe(.relocalizing, at: start)
  #expect(lineage.autoStart(at: start.addingTimeInterval(1), tapped: false) == .wait)
  #expect(lineage.findingDeadline == start.addingTimeInterval(10))
  // Timeout: start without the map.
  #expect(lineage.autoStart(at: start.addingTimeInterval(10), tapped: false) == .withoutMap)
  // Tap during the wait: start at once without the map.
  #expect(lineage.autoStart(at: start.addingTimeInterval(2), tapped: true) == .withoutMap)
  // Relocalized: start on the map, even when that came from a tap's moment.
  let found = lineage.observe(.normal, at: start.addingTimeInterval(4))
  #expect(found)
  #expect(lineage.autoStart(at: start.addingTimeInterval(4), tapped: false) == .withMap)
  #expect(lineage.autoStart(at: start.addingTimeInterval(4), tapped: true) == .withMap)
  #expect(lineage.findingDeadline == nil)
  // No saved map: Record starts straight away, as before.
  let plain = ARSessionLineage(place: place, loaded: nil)
  #expect(plain.autoStart(at: start, tapped: false) == .withMap && plain.findingDeadline == nil)
}
