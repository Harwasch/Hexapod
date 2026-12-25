import Foundation
import LiveLink

/// One choice in the before-scan place picker.
struct PlacePickEntry: Identifiable, Sendable, Equatable {
  let id: UUID
  let name: String
  /// Where the place's newest local scan started, when it had GPS.
  let latitude: Double?
  let longitude: Double?
  let date: Date
  /// The newest local scan's folder, for the thumbnail.
  let thumbnail: URL?

  /// Great-circle metres to a fix, or nil when the place has no GPS.
  func metres(toLatitude lat: Double, longitude lon: Double) -> Double? {
    guard let latitude, let longitude else { return nil }
    let r = 6_371_000.0, rad = Double.pi / 180
    let dLat = (lat - latitude) * rad, dLon = (lon - longitude) * rad
    let a = sin(dLat / 2) * sin(dLat / 2)
      + cos(latitude * rad) * cos(lat * rad) * sin(dLon / 2) * sin(dLon / 2)
    return 2 * r * asin(min(1, sqrt(a)))
  }

  /// Nearest first when the phone has a fix; places without GPS follow, newest first.
  static func ordered(_ places: [Self], latitude: Double?, longitude: Double?, limit: Int = 12) -> [Self] {
    func distance(_ place: Self) -> Double? {
      guard let latitude, let longitude else { return nil }
      return place.metres(toLatitude: latitude, longitude: longitude)
    }
    return Array(places.sorted { a, b in
      switch (distance(a), distance(b)) {
      case let (x?, y?) where x != y: return x < y
      case (.some, nil): return true
      case (nil, .some): return false
      default: return a.date == b.date ? a.id.uuidString < b.id.uuidString : a.date > b.date
      }
    }.prefix(limit))
  }
}

/// The latest ARWorldMap per place, on this phone only. One file per place, written
/// atomically: a 4-byte metadata length, the JSON metadata, then the archived map.
struct PlaceMapMeta: Codable, Sendable, Equatable {
  /// The ARSession the map came from; a session restored from it reuses this id.
  let arSessionId: UUID
  /// The scan that saved it.
  let scanId: UUID
  let savedAt: Date
}

struct PlaceMapStore: Sendable {
  let root: URL
  static let maxBytes = 256 << 20

  #if os(iOS)
    static var shared: Self {
      let base = (try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
        appropriateFor: nil, create: true)) ?? FileManager.default.temporaryDirectory
      return Self(root: base.appendingPathComponent("PlaceMaps", isDirectory: true))
    }
  #endif

  private func url(_ place: UUID) -> URL { root.appendingPathComponent(place.uuidString + ".worldmap") }

  func save(_ map: Data, meta: PlaceMapMeta, place: UUID) throws {
    let header = try JSONEncoder().encode(meta)
    guard !map.isEmpty, header.count < 1 << 16, map.count + header.count <= Self.maxBytes else {
      throw CocoaError(.fileWriteInvalidFileName)
    }
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    var data = Data()
    withUnsafeBytes(of: UInt32(header.count).littleEndian) { data.append(contentsOf: $0) }
    data.append(header)
    data.append(map)
    // Replaces the previous map for the place in one rename: only the latest is kept.
    try data.write(to: url(place), options: .atomic)
  }

  func load(_ place: UUID) -> (map: Data, meta: PlaceMapMeta)? {
    let file = url(place)
    guard let size = (try? file.resourceValues(forKeys: [.fileSizeKey]))?.fileSize,
      size > 4, size <= Self.maxBytes + (1 << 16) + 4,
      let data = try? Data(contentsOf: file) else { return nil }
    let length = data.prefix(4).enumerated().reduce(0) { $0 | Int($1.element) << (8 * $1.offset) }
    guard length > 0, data.count > 4 + length,
      let meta = try? JSONDecoder().decode(PlaceMapMeta.self, from: data.subdata(in: 4..<(4 + length)))
    else { return nil }
    return (data.subdata(in: (4 + length)..<data.count), meta)
  }

  func remove(_ place: UUID) { try? FileManager.default.removeItem(at: url(place)) }
}

/// What the camera's current ARSession knows about its world, for the scan-start payload
/// and the Stop-time map save. MainActor-owned by the camera model.
struct ARSessionLineage: Sendable, Equatable {
  enum Tracking: Sendable, Equatable { case normal, relocalizing, limited, unavailable }

  let sessionID: UUID
  /// The saved map this session started from, if any.
  let loaded: PlaceMapMeta?
  let place: UUID?
  /// When the saved map was handed to ARKit.
  let loadedAt: Date?
  private(set) var relocalizedAt: Date?
  private(set) var trackingResets = 0
  private var last: Tracking?

  /// How long a loaded map may hold the session in relocalizing/limited tracking. Until
  /// ARKit recognises the area there is no mesh, no keyframes and so no admission.
  static let relocalizeTimeout: TimeInterval = 10

  /// A fresh session gets a new id; one restored from a saved map reuses the map's id.
  init(place: UUID?, loaded: PlaceMapMeta?, newID: UUID = UUID(), loadedAt: Date? = nil,
    trackingResets: Int = 0) {
    self.place = place
    self.loaded = loaded
    self.loadedAt = loaded == nil ? nil : loadedAt ?? Date()
    self.trackingResets = trackingResets
    sessionID = loaded?.arSessionId ?? newID
  }

  /// True when the loaded map has had its time and ARKit never relocalized into it.
  func abandonsMap(at now: Date) -> Bool {
    guard loaded != nil, !relocalized, let loadedAt else { return false }
    return now.timeIntervalSince(loadedAt) >= Self.relocalizeTimeout
  }

  enum RecordStart: Equatable, Sendable {
    /// The session is fresh, or already relocalized into the saved map.
    case keep
    /// A map is loaded but not relocalized: rerun without it before the first frame.
    case dropMap
    /// The session never loaded a map but was prepared for another place: record on it
    /// as a fresh session for the target.
    case fresh
  }

  /// What Record does with the session. The session is never rerun once recording starts.
  /// A map that is not relocalized, or belongs to another place, goes before the first frame.
  func atRecord(for target: UUID?) -> RecordStart {
    if loaded != nil && (!relocalized || place != target) { return .dropMap }
    return place == target ? .keep : .fresh
  }

  enum AutoStart: Equatable, Sendable {
    /// Keep the live camera up with Finding place: ARKit is still looking for the map.
    case wait
    /// Record now on this session (no map, or the map relocalized).
    case withMap
    /// Record now without the map (the wait ran out, or Record was tapped during it).
    case withoutMap
  }

  /// Whether Record starts yet. Only a loaded, not yet relocalized map makes it wait, for
  /// at most `relocalizeTimeout`; a tap during the wait starts at once without the map.
  func autoStart(at now: Date, tapped: Bool) -> AutoStart {
    guard loaded != nil, !relocalized else { return .withMap }
    if tapped || abandonsMap(at: now) { return .withoutMap }
    return .wait
  }

  /// When the wait for the map ends at the latest.
  var findingDeadline: Date? {
    guard loaded != nil, !relocalized, let loadedAt else { return nil }
    return loadedAt.addingTimeInterval(Self.relocalizeTimeout)
  }

  /// The session rerun without the map: a new id, no previous scan, the reset counted.
  /// It is fresh for the map-save rules, so its map may replace the saved one.
  func withoutMap(newID: UUID = UUID()) -> Self {
    Self(place: place, loaded: nil, newID: newID, trackingResets: trackingResets + 1)
  }

  var relocalized: Bool { relocalizedAt != nil }

  /// Grow the place's map only from a session that started fresh or rejoined the saved map.
  /// A session that loaded a map and never relocalized lives in another frame: keep the old map.
  var savesMap: Bool { loaded == nil || relocalized }

  /// True exactly once: when a session that loaded a map reports normal tracking after
  /// relocalizing into it.
  mutating func observe(_ state: Tracking, at date: Date) -> Bool {
    defer { last = state }
    guard state != last else { return false }
    if state != .normal, last == .normal { trackingResets += 1 }
    guard state == .normal, loaded != nil, relocalizedAt == nil, last == .relocalizing else { return false }
    relocalizedAt = date
    return true
  }

  var start: ScanSession {
    ScanSession(arSessionId: sessionID, previousScanId: loaded?.scanId, walkedM: nil,
      trackingResets: loaded == nil && trackingResets == 0 ? nil : trackingResets,
      relocalized: loaded == nil ? nil : relocalized, relocalizedAt: relocalizedAt)
  }
}

extension SceneHTTP {
  /// STUB (live-clarity contracts, "iOS worker requests"): the place-scenes schema has no
  /// published relocalization event route yet. Until it does, the event is kept in the
  /// scan's journal only. Replace the body with the POST once the route exists.
  static func relocalized(scanID: UUID, session: ScanSession, pose: [Float]?, directory: URL) {
    let when = session.relocalizedAt.map { ISO8601DateFormatter().string(from: $0) } ?? "unknown"
    SessionJournal.note(.reconstruction(stage: "relocalized", outcome: when), in: directory)
  }
}
