import Foundation
import LiveSplat
import Networking
import Synchronization
import Testing

@testable import AppSupport

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private struct Room {
  let scene = UUID()
  var scans = [String]()
  var elements = [String]()

  mutating func scan(_ sensor: UUID, day: Int, placement: String = "locked", result: String = "aligned", group: UUID? = nil) {
    scans.append("""
      {"id":"\(UUID())","sensorId":"\(sensor)","startedAt":"2026-01-0\(day)T00:00:00Z","placement":"\(placement)",
       "result":"\(result)","sceneGroup":\(group.map { "\"\($0)\"" } ?? "null")}
      """)
  }
  mutating func model(_ sensor: UUID, _ version: Int, suffix: String = "lod0", lod: Int = 0, extra: String = "") {
    elements.append("""
      {"id":"real:\(sensor.uuidString.lowercased()):\(suffix)","version":\(version),"layer":"real","class":"mesh-lod",
       "lod":\(lod),"createdAt":"2026-01-01T00:00:00Z","evidenceRefs":[],"pose":[1,2,3,0,0,0,1]\(extra)}
      """)
  }
  var body: Data {
    Data("""
      {"scene":{"id":"\(scene)"},"sensors":[],"elements":[\(elements.joined(separator: ","))],
       "scans":[\(scans.joined(separator: ","))]}
      """.utf8)
  }
  func versions() throws -> [Int] { try PlaceFeed.decode(PlaceSnapshot.self, body).models.map(\.version) }
}

@Test func aPlaceDrawsTheNewestTexturedBuildOfEveryScan() throws {
  let a = UUID(), b = UUID()
  var room = Room()
  room.scan(a, day: 1)
  room.scan(b, day: 2)
  room.model(a, 3, extra: #","supersededAt":"2026-01-02T00:00:00Z""#)
  room.model(a, 5)
  // The newer scan is still building: the earlier model stays.
  #expect(try room.versions() == [5])
  room.model(a, 6, suffix: "lod1", lod: 1)
  room.model(a, 7, suffix: "focus:job:lod0")
  room.model(b, 8, extra: #","hidden":true"#)
  #expect(try room.versions() == [5])
  room.model(b, 9)
  #expect(try room.versions() == [9, 5])
  let parts = try PlaceFeed.decode(PlaceSnapshot.self, room.body).models
  #expect(parts.allSatisfy { $0.pose == [1, 2, 3, 0, 0, 0, 1] })
}

@Test func blockVersionsFollowOnlyTheChosenLevelAndItsEvidence() {
  let a = UUID(), b = UUID()
  func row(_ sensor: UUID, _ version: Int, suffix: String = "blocks", layer: String = "real",
    kind: String = "mesh-blocks", evidence: [String]? = ["scan", "build"]) -> PlaceSnapshot.Element {
    .init(id: "real:\(sensor):\(suffix)", version: version, layer: layer, class: kind,
      createdAt: Date(), evidenceRefs: evidence, lod: kind == "mesh-lod" ? 0 : nil)
  }
  func models(_ elements: [PlaceSnapshot.Element]) -> [PlaceModelPart] {
    PlaceSnapshot(scene: .init(id: UUID()), sensors: [], elements: elements).models
  }
  let old = row(a, 1, suffix: "lod0", kind: "mesh-lod", evidence: ["earlier"])
  let level = row(a, 3, suffix: "lod0", kind: "mesh-lod")
  let other = row(b, 2, suffix: "lod0", kind: "mesh-lod")
  var hidden = row(a, 11), superseded = row(a, 12)
  hidden.hidden = true
  superseded.supersededAt = Date()
  for bad in [hidden, superseded, row(a, 0), row(a, -1), row(b, 4), row(a, 5, layer: "photo"),
    row(a, 6, kind: "mesh"), row(a, 7, suffix: "focus:job:blocks"), row(a, 8, suffix: "blocks:more"),
    row(a, 9, evidence: ["earlier"]), row(a, 10, evidence: ["build", "scan"]), row(a, 13, evidence: nil)] {
    let parts = models([old, bad, level])
    #expect(parts.map(\.version) == [3])
    #expect(parts.first?.blockVersion == nil)
  }
  var missing = level
  missing.evidenceRefs = nil
  #expect(models([missing, row(a, 4, evidence: nil)]).first?.blockVersion == nil)
  let before = models([level, other])
  let after = models([row(b, 6), old, row(a, 5), other, row(a, 4), level, row(a, 7, evidence: ["earlier"])])
  #expect(after.map(\.blockVersion) == [5, 6])
  #expect(before == after)
  #expect(models([row(a, 4)]).isEmpty)
}

@Test func blockVersionsAreOptionalInOldModelAndCardFiles() throws {
  let data = Data(#"[{"version":4},{"version":3,"pose":[1,2,3,0,0,0,1]}]"#.utf8)
  let old = try JSONDecoder().decode([PlaceModelPart].self, from: data)
  #expect(old.map(\.blockVersion) == [nil, nil])
  #expect(old == [PlaceModelPart(version: 4, pose: nil, blockVersion: 7),
    PlaceModelPart(version: 3, pose: [1, 2, 3, 0, 0, 0, 1], blockVersion: 9)])
}

@Test func blockVersionsSurviveOfflineWithoutReloadingLevelZeroOrRedrawingItsCard() async throws {
  let cache = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: cache) }
  let sensor = UUID()
  var room = Room()
  room.model(sensor, 4)
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)
  let feed = try #require(PlaceFeed(place: .scene(room.scene), configuration: config))
  let snapshot = Mutex(room.body)
  let fetched = Mutex([String]())
  let store = PlaceModelStore(cache: cache) { request in
    let name = request.url!.lastPathComponent
    if name == "snapshot" { return snapshot.withLock { $0 } }
    fetched.withLock { $0.append(name) }
    return Data("glTF".utf8)
  }
  let start = Date()
  let picture = Data([1])
  #expect(await store.card(feed, now: start) { _ in picture } == .picture(picture))
  let old = try #require(await store.saved(room.scene))
  #expect(old.first?.blockVersion == nil)
  #expect(old != [PlaceModelPart(version: 4, pose: nil)])
  #expect(old != [PlaceModelPart(version: 5, pose: old[0].pose)])

  for version in [5, 6] {
    room.elements.append("""
      {"id":"real:\(sensor):blocks","version":\(version),"layer":"real","class":"mesh-blocks",
       "createdAt":"2026-01-01T00:00:00Z","evidenceRefs":[]}
      """)
    let body = room.body
    snapshot.withLock { $0 = body }
    let parts = try PlaceFeed.decode(PlaceSnapshot.self, body).models
    #expect(parts == old)
    #expect(parts.first?.blockVersion == version)
    if version == 6 {
      await store.rememberBlocks(PlaceModels(feed: feed, parts: parts))
      #expect(await store.saved(room.scene)?.first?.blockVersion == version)
    }
    let result = await store.card(feed, now: start + Double(version) * 60) { _ in
      Issue.record("Blocks alone redrew the card")
      return nil
    }
    #expect(result == .unchanged)
    #expect(await store.saved(room.scene)?.first?.blockVersion == version)
  }
  _ = try await store.files(feed, old)
  #expect(await store.saved(room.scene)?.first?.blockVersion == nil)
  #expect(await store.picture(room.scene) == picture)
  #expect(fetched.withLock { $0 } == ["4"])
}

@Test func aScanPlacedByGPSAloneIsNeverDrawnOverTheOthers() throws {
  let main = UUID(), loose = UUID(), first = UUID(), second = UUID(), stray = UUID()
  var room = Room()
  room.scan(first, day: 1, group: main)
  room.scan(second, day: 2, group: main)
  room.scan(stray, day: 3, placement: "approximate", group: loose)
  room.model(first, 1)
  room.model(second, 2)
  // Nothing to see of the newest scan yet.
  #expect(try room.versions() == [2, 1])
  room.model(stray, 3)
  #expect(try room.versions() == [3])
}

@Test func placeModelsAreFetchedOnceAndSurviveFailuresAndDeletion() async throws {
  let fm = FileManager.default
  let cache = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? fm.removeItem(at: cache) }
  let sensor = UUID()
  var room = Room()
  room.scan(sensor, day: 1)
  room.model(sensor, 4)
  struct Server { var snapshot: Data; var down = false; var asked = [String]() }
  let server = Mutex(Server(snapshot: room.body))
  let config = ServiceConfiguration(baseURL: URL(string: "https://example.invalid"), writeToken: UUID().uuidString)
  let feed = try #require(PlaceFeed(place: .scene(room.scene), configuration: config))
  let store = PlaceModelStore(cache: cache) { request in
    #expect(request.value(forHTTPHeaderField: "Authorization") != nil)
    return try server.withLock {
      let name = request.url!.lastPathComponent
      $0.asked.append(name)
      if $0.down { throw URLError(.notConnectedToInternet) }
      return name == "snapshot" ? $0.snapshot : Data("glTF\(name)".utf8)
    }
  }
  let draw: PlaceModelStore.Draw = { files in
    try? Data(files.map { try Data(contentsOf: $0.url) }.joined())
  }
  let start = Date()
  #expect(await store.saved(room.scene) == nil)
  #expect(await store.card(feed, now: start, draw: draw) == .picture(Data("glTF4".utf8)))
  #expect(await store.card(feed, now: start + 5, draw: draw) == .unchanged)
  #expect(await store.card(feed, now: start + 60, draw: draw) == .unchanged)
  #expect(server.withLock { $0.asked } == ["snapshot", "4", "snapshot"])
  // A failed read keeps the last model and its picture.
  room.elements = []
  room.model(sensor, 9)
  let newer = room.body
  server.withLock { $0.snapshot = newer; $0.down = true }
  #expect(await store.card(feed, now: start + 120, draw: draw) == .unchanged)
  #expect(await store.picture(room.scene) == Data("glTF4".utf8))
  #expect(await store.saved(room.scene)?.map(\.version) == [4])
  server.withLock { $0.down = false }
  #expect(await store.card(feed, now: start + 180, draw: draw) == .picture(Data("glTF9".utf8)))
  #expect(await store.saved(room.scene)?.map(\.version) == [9])
  let folder = cache.appendingPathComponent("\(PlaceModelStore.folder)/\(room.scene.uuidString)")
  #expect(try Set(fm.contentsOfDirectory(atPath: folder.path)) == ["9.glb", "card.png", "card.json", "model.json"])
  await store.keep([room.scene])
  #expect(await store.picture(room.scene) != nil)
  await store.keep([])
  #expect(!fm.fileExists(atPath: folder.path))
  // Every scan with a model was deleted.
  room.elements = []
  let empty = room.body
  server.withLock { $0.snapshot = empty }
  #expect(await store.card(feed, now: start + 240, draw: draw) == .none)
}

/// A room of three flat sides, as finely triangulated as a real scan.
private func corner(_ n: Int) -> ScanMesh {
  var mesh = ScanMesh()
  for side in 0..<3 {
    var vertices = [SIMD3<Float>](), faces = [ScanMesh.Face]()
    for i in 0...n {
      for j in 0...n {
        let u = 4 * Float(i) / Float(n), v = 4 * Float(j) / Float(n)
        vertices.append(side == 0 ? SIMD3(u, 0, v) : side == 1 ? SIMD3(0, u, v) : SIMD3(u, v, 0))
      }
    }
    for i in 0..<n {
      for j in 0..<n {
        let a = UInt32(i * (n + 1) + j), b = a + 1, c = a + UInt32(n + 1), d = c + 1
        faces.append(.init(SIMD3(a, b, c), classification: UInt8(side + 1)))
        faces.append(.init(SIMD3(b, d, c), classification: UInt8(side + 1)))
      }
    }
    mesh.append(ScanMesh(vertices: vertices, faces: faces))
  }
  return mesh
}

@Test func aShrunkScanKeepsItsSurfaceWithoutHoles() throws {
  func area(_ mesh: ScanMesh) -> Float {
    mesh.faces.reduce(0) { sum, face in
      let a = mesh.vertices[Int(face.indices.x)]
      let u = mesh.vertices[Int(face.indices.y)] - a, v = mesh.vertices[Int(face.indices.z)] - a
      let n = SIMD3(u.y * v.z - u.z * v.y, u.z * v.x - u.x * v.z, u.x * v.y - u.y * v.x)
      return sum + (n * n).sum().squareRoot() / 2
    }
  }
  for n in [90, 260] {
    let mesh = corner(n)
    let small = try #require(ScanPreviewGeometry.reduced(mesh))
    #expect(small.faces.count <= ScanPreviewGeometry.faceLimit && small.faces.count > 4000)
    #expect(area(small) > 0.93 * area(mesh) && area(small) < 1.02 * area(mesh))
    // Inside the surface every edge has a triangle on both sides.
    var edges = [SIMD2<UInt32>: Int]()
    for f in small.faces.map(\.indices) {
      for (a, b) in [(f.x, f.y), (f.y, f.z), (f.z, f.x)] { edges[SIMD2(min(a, b), max(a, b)), default: 0] += 1 }
    }
    let torn = edges.filter { edge, count in
      guard count == 1 else { return false }
      let middle = (small.vertices[Int(edge.x)] + small.vertices[Int(edge.y)]) / 2
      let high = [middle.x, middle.y, middle.z].filter { $0 > 3.7 }.count
      let low = [middle.x, middle.y, middle.z].filter { $0 < 0.3 }.count
      return high == 0 && low < 2
    }
    #expect(torn.isEmpty)
  }
}

@Test func thePictureOfARoomFitsEveryCornerTightly() {
  let points = [SIMD3<Float>(0, 0, 0), SIMD3(6, 0, 0), SIMD3(0, 2.5, 0), SIMD3(6, 2.5, 4), SIMD3(0, 0, 4), SIMD3(6, 0, 4)]
  let p = GalleryCamera.fit(points).pose
  var reach: Float = 0
  for point in points {
    let d = point - SIMD3(p[3], p[7], p[11])
    let depth = -(d * SIMD3(p[2], p[6], p[10])).sum()
    #expect(depth > 0)
    for axis in [SIMD3(p[0], p[4], p[8]), SIMD3(p[1], p[5], p[9])] {
      reach = max(reach, abs((d * axis).sum()) * GalleryCamera.focal / depth)
    }
  }
  #expect(reach < 1 && reach > 0.9)
}

/// A file as the pipeline writes it: quantized corners, the scale on the node.
private func glb(_ corners: [SIMD3<UInt16>], scale: Double, at: [Double], cut: Int = 0) -> Data {
  var bin = Data()
  func put(_ value: UInt16) { bin.append(contentsOf: [UInt8(value & 255), UInt8(value >> 8)]) }
  for corner in corners { for i in 0..<3 { put(corner[i]) }; put(0) }
  let points = bin.count
  for i in corners.indices { put(UInt16(i)) }
  while bin.count % 4 != 0 { bin.append(0) }
  var json = Data("""
    {"asset":{"version":"2.0"},"scenes":[{"nodes":[0]}],"nodes":[{"children":[1],"translation":\(at)},
     {"mesh":0,"scale":[\(scale),\(scale),\(scale)]}],
     "meshes":[{"primitives":[{"attributes":{"POSITION":0},"indices":1}]}],
     "accessors":[{"bufferView":0,"componentType":5123,"count":\(corners.count),"type":"VEC3"},
      {"bufferView":1,"componentType":5123,"count":\(corners.count),"type":"SCALAR"}],
     "bufferViews":[{"buffer":0,"byteLength":\(points),"byteStride":8},
      {"buffer":0,"byteOffset":\(points),"byteLength":\(corners.count * 2)}]}
    """.utf8)
  while json.count % 4 != 0 { json.append(32) }
  func word(_ value: Int) -> Data { Data((0..<4).map { UInt8(value >> (8 * $0) & 255) }) }
  let body = word(json.count) + Data("JSON".utf8) + json + word(bin.count) + Data([0x42, 0x49, 0x4E, 0]) + bin
  return (Data("glTF".utf8) + word(2) + word(12 + body.count) + body).dropLast(cut)
}

@Test func theTrianglesOfAPublishedModelAreReadWhereTheyStand() throws {
  let file = glb([SIMD3(0, 0, 0), SIMD3(100, 0, 0), SIMD3(0, 200, 0)], scale: 0.01, at: [1, 0, 0])
  let half = 0.5.squareRoot()
  // A quarter turn about up, then 5 m along x.
  let corners = try #require(PlaceModelGeometry.corners(file, pose: [5, 0, 0, 0, half, 0, half]))
  for (corner, expected) in zip(corners, [SIMD3<Float>(5, 0, -1), SIMD3(5, 0, -2), SIMD3(5, 2, -1)]) {
    #expect((corner - expected).max() < 1e-4 && (expected - corner).max() < 1e-4)
  }
  #expect(corners.count == 3)
  #expect(PlaceModelGeometry.corners(glb([SIMD3(0, 0, 0)], scale: 1, at: [0, 0, 0], cut: 4)) == nil)
  #expect(PlaceModelGeometry.corners(Data("glTF".utf8)) == nil)
}

/// A flat wall of small squares, facing `normal` (x or z).
private func wall(_ from: SIMD3<Float>, _ u: SIMD3<Float>, _ v: SIMD3<Float>, _ n: Int = 24) -> [SIMD3<Float>] {
  (0..<n * n).flatMap { i -> [SIMD3<Float>] in
    let a = u / Float(n), b = v / Float(n)
    let at = from + a * Float(i % n) + b * Float(i / n)
    return [at, at + a, at + a + b, at, at + a + b, at + b]
  }
}

@Test func strayPiecesDoNotMakeTheRoomSmall() {
  let floor = wall(SIMD3(0, 0, 4), SIMD3(4, 0, 0), SIMD3(0, 0, -4))
  let stray = wall(SIMD3(20, 9, 20), SIMD3(0.1, 0, 0), SIMD3(0, 0, -0.1), 1)
  let clean = GalleryCamera.view(floor, cut: true), crumbs = GalleryCamera.view(floor + stray, cut: true)
  #expect(abs(clean.orbit.distance - crumbs.orbit.distance) < 0.3)
  let shown = GalleryCamera.covered(floor, crumbs, cut: true)
  #expect(shown > GalleryCamera.cells * GalleryCamera.cells / 5)
}

@Test func aRoomScannedFromOneSideIsSeenFromThere() {
  // One wall whose photographed side faces away from the usual corner.
  let away = wall(SIMD3(4, 0, 0), SIMD3(-4, 0, 0), SIMD3(0, 2.5, 0))
  let usual = GalleryCamera.View(orbit: GalleryCamera.fit(away, yaw: 0.45), near: 0.01)
  #expect(GalleryCamera.covered(away, usual, cut: true) == 0)
  let view = GalleryCamera.view(away, cut: true)
  #expect(GalleryCamera.covered(away, view, cut: true) > GalleryCamera.cells * GalleryCamera.cells / 4)
  // Seen well enough from the usual corner, it is not turned around.
  let toward = wall(SIMD3(0, 0, 0), SIMD3(4, 0, 0), SIMD3(0, 2.5, 0)) + wall(SIMD3(0, 0, 4), SIMD3(4, 0, 0), SIMD3(0, 0, -4))
    + wall(SIMD3(0, 0, 4), SIMD3(0, 0, -4), SIMD3(0, 2.5, 0))
  #expect(GalleryCamera.view(toward, cut: true).orbit.yaw == 0.45)
}

#if DEBUG
  @Test func aModelPackedLikeRealScansIsReadAndSeenIntoFromAnyCorner() throws {
    let cache = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: cache) }
    #expect(PlaceBoards.seeded(.scene(UUID()), cache: cache) == nil)
    let models = try #require(PlaceBoards.seeded(.scene(PlaceBoards.library), cache: cache))
    #expect(models.parts.map(\.version) == [1])
    let glb = try Data(contentsOf: cache.appendingPathComponent("\(PlaceModelStore.folder)/\(PlaceBoards.library)/1.glb"))
    let corners = try #require(PlaceModelGeometry.corners(glb))
    for (axis, size) in [Float(4), 2.6, 3].enumerated() {
      let along = corners.map { $0[axis] }
      #expect(abs((along.max() ?? 0) - size) < 0.01 && abs(along.min() ?? 1) < 0.01)
    }
    // Back faces cut, the room is open towards the camera and fills a good part of the picture.
    let view = GalleryCamera.view(corners, cut: true)
    let inside = GalleryCamera.covered(corners, view, cut: true)
    #expect(inside > GalleryCamera.cells * GalleryCamera.cells * 3 / 10)
  }
#endif
