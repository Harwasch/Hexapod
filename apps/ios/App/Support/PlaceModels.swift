import Foundation

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// One scan's textured surface in its place: the coarse whole-scan level the server
/// publishes with every build, and where it stands in the place.
struct PlaceModelPart: Codable, Equatable, Sendable {
  let version: Int
  /// x, y, z, then a quaternion x, y, z, w. Nil: the scan's own frame is the place's.
  let pose: [Double]?
  var blockVersion: Int?

  // The viewer's load task and the gallery picture depend only on level 0.
  static func == (lhs: Self, rhs: Self) -> Bool {
    lhs.version == rhs.version && lhs.pose == rhs.pose
  }
}

extension PlaceSnapshot {
  static let modelLimit = 8

  /// What the website draws for this place: the newest textured build of every scan. An
  /// older build stays until its replacement is published. A scan placed by GPS alone can
  /// be metres off, so it is never drawn over the others.
  var models: [PlaceModelPart] {
    var newest = [UUID?: Element]()
    for item in elements where item.layer == "real" && item.class == "mesh-lod" && item.lod == 0
      && item.hidden != true && item.supersededAt == nil && item.version > 0
      && !item.id.contains(":focus:") {
      let sensor = Self.publisher(item.id)
      if let old = newest[sensor], old.version >= item.version { continue }
      newest[sensor] = item
    }
    let apart = separate(from: newest)
    return newest.filter { !apart.contains($0.key) }.values.sorted { $0.version > $1.version }
      .prefix(Self.modelLimit).map {
        PlaceModelPart(version: $0.version, pose: $0.pose, blockVersion: blockVersion(for: $0))
      }
  }

  private func blockVersion(for level: Element) -> Int? {
    func sensor(_ id: String, _ suffix: String) -> UUID? {
      let parts = id.split(separator: ":", omittingEmptySubsequences: false)
      guard parts.count == 3, parts[0] == "real", parts[2] == suffix else { return nil }
      return UUID(uuidString: String(parts[1]))
    }
    guard let scan = sensor(level.id, "lod0"), let evidence = level.evidenceRefs else { return nil }
    return elements.lazy.filter {
      $0.layer == "real" && $0.class == "mesh-blocks" && $0.hidden != true && $0.supersededAt == nil
        && $0.version > 0 && sensor($0.id, "blocks") == scan && $0.evidenceRefs == evidence
    }.map(\.version).max()
  }

  /// real:<sensor>:lod0
  private static func publisher(_ id: String) -> UUID? {
    let parts = id.split(separator: ":")
    return parts.count >= 2 && parts[0] == "real" ? UUID(uuidString: String(parts[1])) : nil
  }

  /// The same choice as shownScenes on the website: the newest scan with something to see
  /// decides which group is drawn.
  private func separate(from models: [UUID?: Element]) -> Set<UUID?> {
    let placed = (scans ?? []).filter {
      $0.sensorId != nil && $0.result != "pending" && $0.result != "unregistered"
    }.sorted { $0.startedAt == $1.startedAt ? $0.id.uuidString < $1.id.uuidString : $0.startedAt < $1.startedAt }
    guard let anchor = placed.first(where: { $0.placement == "locked" }) ?? placed.first else { return [] }
    let main = anchor.group
    let loose = Set(placed.filter { $0.placement == "approximate" }.map(\.group)).subtracting([main])
    guard !loose.isEmpty, let latest = placed.last(where: { models[$0.sensorId] != nil }) else { return [] }
    func room(_ scan: Scan) -> UUID { loose.contains(scan.group) ? scan.group : main }
    let shown = room(latest)
    return Set(placed.filter { room($0) != shown }.map(\.sensorId))
  }
}

extension PlaceSnapshot.Scan {
  var group: UUID { sceneGroup ?? id }
}

/// What a place page needs to draw its textured model.
struct PlaceModels: Sendable {
  let feed: PlaceFeed
  let parts: [PlaceModelPart]
  // SwiftUI must see a changed input even when level 0 still compares equal.
  let blockVersions: [Int?]

  init(feed: PlaceFeed, parts: [PlaceModelPart]) {
    self.feed = feed
    self.parts = parts
    blockVersions = parts.map(\.blockVersion)
  }
}

struct PlaceModelFile: Sendable {
  let url: URL
  let pose: [Double]?
}

/// Textured models of the places, and the picture of each for Places. All of it is a copy
/// of what the server holds, so it lives in Caches and iOS may clear it.
actor PlaceModelStore {
  enum Card: Equatable, Sendable { case unchanged, none, picture(Data) }
  typealias Fetch = @Sendable (URLRequest) async throws -> Data
  typealias Draw = @Sendable ([PlaceModelFile]) async -> Data?

  #if os(iOS)
    static let shared = PlaceModelStore(cache: .cachesDirectory)
  #endif
  static let folder = "PlaceModels-v1"
  static let interval: TimeInterval = 45

  private let root: URL
  var blocks: BlockStore
  private let fetch: Fetch
  private var checked = [UUID: Date]()

  init(cache: URL, blockLimit: Int = 500 << 20, fetch: @escaping Fetch = PlaceModelStore.download) {
    root = cache.appendingPathComponent(Self.folder)
    blocks = BlockStore(root: root, limit: blockLimit)
    self.fetch = fetch
  }

  static func download(_ request: URLRequest) async throws -> Data {
    #if os(iOS)
      let (body, response) = try await URLSession.shared.data(for: request, delegate: PhoneReads.Redirects())
    #else
      let (body, response) = try await URLSession.shared.data(for: request)
    #endif
    guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
    return body
  }

  private func directory(_ scene: UUID) -> URL { root.appendingPathComponent(scene.uuidString) }
  private func model(_ scene: UUID, _ part: PlaceModelPart) -> URL {
    directory(scene).appendingPathComponent("\(part.version).glb")
  }

  private func parts(_ scene: UUID, _ name: String) -> [PlaceModelPart]? {
    let file = directory(scene).appendingPathComponent(name + ".json")
    guard let data = ScanPreviewGeometry.mapped(file, limit: 64 << 10),
      let parts = try? JSONDecoder().decode([PlaceModelPart].self, from: data), !parts.isEmpty else { return nil }
    return parts
  }

  private func write(_ parts: [PlaceModelPart], _ scene: UUID, _ name: String) throws {
    try JSONEncoder().encode(parts).write(to: directory(scene).appendingPathComponent(name + ".json"), options: .atomic)
  }

  // Keep offline detail current without making a level 0 load depend on a metadata write.
  private func refreshBlocks(_ scene: UUID, _ parts: [PlaceModelPart], saved: [PlaceModelPart]) {
    if saved.map(\.blockVersion) != parts.map(\.blockVersion) { try? write(parts, scene, "model") }
  }

  func rememberBlocks(_ models: PlaceModels) {
    let scene = models.feed.scene
    guard !Task.isCancelled, let saved = parts(scene, "model"), saved == models.parts else { return }
    refreshBlocks(scene, models.parts, saved: saved)
  }

  /// The last complete model, readable offline and without any request.
  func saved(_ scene: UUID) -> [PlaceModelPart]? {
    guard let parts = parts(scene, "model"),
      parts.allSatisfy({ FileManager.default.fileExists(atPath: model(scene, $0).path) }) else { return nil }
    return parts
  }

  /// The last picture, even while a newer model is still on its way.
  func picture(_ scene: UUID) -> Data? {
    ScanPreviewGeometry.mapped(directory(scene).appendingPathComponent("card.png"), limit: 4 << 20)
  }

  /// Every part on disk, or an error and the earlier model untouched.
  func files(_ feed: PlaceFeed, _ parts: [PlaceModelPart]) async throws -> [PlaceModelFile] {
    let fm = FileManager.default, scene = feed.scene
    try fm.createDirectory(at: directory(scene), withIntermediateDirectories: true)
    for part in parts where !fm.fileExists(atPath: model(scene, part).path) {
      let body = try await fetch(feed.mesh(version: part.version))
      try Task.checkCancellation()
      guard body.starts(with: Data("glTF".utf8)) else { throw URLError(.cannotDecodeContentData) }
      // Deleting the place meanwhile took the folder away. Do not bring it back.
      try body.write(to: model(scene, part), options: .atomic)
    }
    if let saved = self.parts(scene, "model"), saved == parts {
      refreshBlocks(scene, parts, saved: saved)
    } else {
      try write(parts, scene, "model")
      let keep = Set(parts.map { "\($0.version).glb" })
      for name in (try? fm.contentsOfDirectory(atPath: directory(scene).path)) ?? []
        where name.hasSuffix(".glb") && !keep.contains(name) {
        try? fm.removeItem(at: directory(scene).appendingPathComponent(name))
      }
    }
    return parts.map { PlaceModelFile(url: model(scene, $0), pose: $0.pose) }
  }

  /// Ask the server at most every 45 seconds. A failed read keeps the picture that is there.
  func card(_ feed: PlaceFeed, now: Date = Date(), draw: Draw) async -> Card {
    let scene = feed.scene
    if let last = checked[scene], (0..<Self.interval).contains(now.timeIntervalSince(last)) { return .unchanged }
    checked[scene] = now
    do {
      let body = try await fetch(PhoneReads.request(feed.base.appendingPathComponent("snapshot"),
        configuration: feed.configuration))
      let snapshot = try PlaceFeed.decode(PlaceSnapshot.self, body)
      guard snapshot.scene.id == scene else { return .unchanged }
      let parts = snapshot.models
      guard !parts.isEmpty else {
        forget(scene)
        checked[scene] = now
        return .none
      }
      if self.parts(scene, "card") == parts, picture(scene) != nil {
        if let saved = self.parts(scene, "model"), saved == parts {
          refreshBlocks(scene, parts, saved: saved)
        }
        return .unchanged
      }
      let files = try await files(feed, parts)
      guard let png = await draw(files) else { return .unchanged }
      try Task.checkCancellation()
      try png.write(to: directory(scene).appendingPathComponent("card.png"), options: .atomic)
      try write(parts, scene, "card")
      return .picture(png)
    } catch {
      // Scrolled away: the next look may ask again at once.
      if Task.isCancelled { checked[scene] = nil }
      return .unchanged
    }
  }

  func forget(_ scene: UUID) {
    checked[scene] = nil
    blocks.forget(scene)
    try? FileManager.default.removeItem(at: directory(scene))
  }

  /// Deleted places, and those of an account that signed out, leave nothing behind.
  func keep(_ scenes: Set<UUID>) {
    for name in (try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? [] {
      if let scene = UUID(uuidString: name), !scenes.contains(scene) { forget(scene) }
    }
  }
}
