import Foundation
import LiveSplat

struct ScanPath: Sendable {
  struct Point: Equatable, Sendable {
    let position: SIMD3<Float>
    let seconds: Double
    let index: Int
  }

  private struct Frame: Decodable {
    let transform: [Double]
    let timestamp: Double
    let index: Int
    let trackingState: String
  }

  let points: [Point]
  let photos: [Int]
  private let distances: [Double]
  static let limit = 240

  /// Sample complete records across the mapped log without decoding every
  /// depth reference. Include the last record even without a trailing LF.
  init(log: Data) {
    let decoder = JSONDecoder()
    var sampled = [Point]()
    log.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
      var end = bytes.count
      while end > 0 && bytes[end - 1] == 10 { end -= 1 }
      guard end > 0 else { return }
      var previous = -1
      for i in 0..<Self.limit {
        let offset = (end - 1) * i / (Self.limit - 1)
        var start = offset
        while start > 0 && bytes[start - 1] != 10 && offset - start <= 65536 { start -= 1 }
        guard start > previous, offset - start <= 65536 else { continue }
        previous = start
        var stop = start
        while stop < end && bytes[stop] != 10 && stop - start <= 65536 { stop += 1 }
        guard stop - start <= 65536,
          let frame = try? decoder.decode(Frame.self, from: log.subdata(in: start..<stop)),
          frame.trackingState == "normal", frame.transform.count == 16, (0...99_999_999).contains(frame.index),
          frame.timestamp.isFinite, frame.timestamp >= 0, frame.timestamp < 86400,
          frame.timestamp >= (sampled.last?.seconds ?? 0) else { continue }
        let t = frame.transform
        let p = SIMD3(Float(t[3]), Float(t[7]), Float(t[11]))
        guard abs(p.x) < 1e6, abs(p.y) < 1e6, abs(p.z) < 1e6 else { continue }
        sampled.append(Point(position: p, seconds: frame.timestamp, index: frame.index))
      }
    }
    points = sampled
    var lengths = [Double]()
    for i in sampled.indices {
      let delta = sampled[i].position - sampled[max(0, i - 1)].position
      let length = sqrt(Double(delta.x * delta.x + delta.y * delta.y + delta.z * delta.z))
      lengths.append((lengths.last ?? 0) + length)
    }
    if let total = lengths.last, total > 0 {
      distances = lengths.map { $0 / total }
    } else {
      distances = sampled.indices.map { Double($0) / Double(max(1, sampled.count - 1)) }
    }
    let count = min(5, sampled.count)
    photos = (0..<count).map { $0 * (sampled.count - 1) / max(1, count - 1) }
  }

  static let photoSize = CGSize(width: 28, height: 20)

  /// Use one safe rectangle for the photo, its path and the travelling marker.
  static func fits(_ point: CGPoint, in bounds: CGRect) -> Bool {
    let x = photoSize.width / 2 + 6, y = photoSize.height / 2 + 6
    return point.x >= bounds.minX + x && point.x <= bounds.maxX - x
      && point.y >= bounds.minY + y && point.y <= bounds.maxY - y
  }

  static let fallbackDelay = 2.0

  static func project(_ line: [SIMD3<Float>], size: CGSize) -> [CGPoint] {
    guard !line.isEmpty else { return [] }
    let points = line.map { CGPoint(x: CGFloat($0.x - 0.45 * $0.z),
      y: CGFloat(0.6 * $0.z - $0.y)) }
    let box = points.reduce(CGRect.null) { $0.union(CGRect(origin: $1, size: .zero)) }
    let scale = min(size.width, size.height) * 0.7 / max(0.1, max(box.width, box.height))
    let projected = points.map { CGPoint(x: size.width / 2 + ($0.x - box.midX) * scale,
      y: size.height / 2 + ($0.y - box.midY) * scale) }
    return projected
  }

  /// Only the confirmed prefix may be visible while the mesh is still loading.
  func fallback(after seconds: Double, share: Double?) -> [SIMD3<Float>] {
    guard seconds >= Self.fallbackDelay else { return [] }
    let last = lastIndex(through: share)
    guard last >= 0 else { return [] }
    var line = points[...last].map(\.position)
    if let share, let tip = position(at: share), tip != line.last { line.append(tip) }
    return line
  }

  /// Measure along the recorded line, independent of the phone's speed.
  /// Interpolate the tip so the marker never leads the confirmed prefix.
  func position(at share: Double) -> SIMD3<Float>? {
    guard !points.isEmpty, (0...1).contains(share) else { return nil }
    let i = distances.lastIndex(where: { $0 <= share }) ?? 0
    let p = points[i].position
    guard i + 1 < points.count else { return p }
    let local = (share - distances[i]) / (distances[i + 1] - distances[i])
    return p + (points[i + 1].position - p) * Float(local)
  }

  func lastIndex(through share: Double?) -> Int {
    guard let share else { return points.count - 1 }
    guard share > 0 else { return -1 }
    return distances.lastIndex(where: { $0 <= share }) ?? -1
  }
}

struct ScanPreviewGeometry: Sendable {
  let mesh: ScanMesh?
  let path: ScanPath
  static let faceLimit = 18000
  static let folder = "ScanPreviews-v2"
  /// Its meshes and pictures were thinned by leaving triangles out.
  private static let retired = "ScanPreviews-v1"

  static func removePreviews(for id: String, cache: URL) {
    clean(cache) { $0 == id }
    Task { await GalleryPreviews.shared.forget(id, cache: cache) }
  }

  static func removeOrphans(captures: URL, cache: URL) {
    // Freeing an upload leaves the capture directory. Only deletion removes it.
    let names: Set<String>
    do { names = Set(try FileManager.default.contentsOfDirectory(atPath: captures.path)) }
    catch let error as CocoaError where error.code == .fileReadNoSuchFile { names = [] }
    catch { return } // A locked phone can make the inventory temporarily unreadable.
    clean(cache) { !names.contains($0) }
    try? FileManager.default.removeItem(at: cache.appendingPathComponent(retired))
  }

  private static func clean(_ cache: URL, removing: (String) -> Bool) {
    let fm = FileManager.default
    let directory = cache.appendingPathComponent(folder)
    guard let info = try? directory.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
      info.isDirectory == true, info.isSymbolicLink == false,
      let names = try? fm.contentsOfDirectory(atPath: directory.path) else { return }
    for name in names where name.hasSuffix(".ply") || name.hasSuffix(".png") {
      // Read the size and timestamp from the right. Scan ids can contain dashes.
      let key = name.dropLast(4)
      guard let stamp = key.lastIndex(of: "-"), Double(key[key.index(after: stamp)...]) != nil,
        let size = key[..<stamp].lastIndex(of: "-"), Int(key[key.index(after: size)..<stamp]) != nil,
        removing(String(key[..<size])) else { continue }
      let file = directory.appendingPathComponent(name)
      guard let entry = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]),
        entry.isRegularFile == true, entry.isSymbolicLink == false else { continue }
      try? fm.removeItem(at: file)
    }
  }

  static func mapped(_ file: URL, limit: Int) -> Data? {
    guard let info = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
      info.isRegularFile == true, info.isSymbolicLink != true,
      let size = info.fileSize, (1...limit).contains(size) else { return nil }
    return try? Data(contentsOf: file, options: .alwaysMapped)
  }

  static func readPath(_ directory: URL) -> ScanPath {
    ScanPath(log: mapped(directory.appendingPathComponent("frames.jsonl"), limit: 64 << 20) ?? Data())
  }

  init(directory: URL, cache: URL?, path: ScanPath? = nil) {
    self.path = path ?? Self.readPath(directory)
    mesh = Self.cachedMesh(directory: directory, cache: cache)
  }

  static func readableSize(_ bytes: Int?) -> Bool {
    (1...ScanMesh.maximumEncodedBytes).contains(bytes ?? 0)
  }

  static func version(_ directory: URL) -> String? {
    let source = ScanSidecars(capture: directory).meshURL
    guard let info = try? source.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey,
      .isSymbolicLinkKey, .isRegularFileKey]), info.isRegularFile == true, info.isSymbolicLink != true,
      let size = info.fileSize, readableSize(size) else { return nil }
    let stamp = info.contentModificationDate?.timeIntervalSince1970 ?? 0
    return "\(directory.lastPathComponent)-\(size)-\(stamp)"
  }

  static func cachedMesh(directory: URL, cache: URL?) -> ScanMesh? {
    let source = ScanSidecars(capture: directory).meshURL
    guard let version = version(directory) else { return nil }
    let key = version + ".ply"
    let target = cache?.appendingPathComponent(folder).appendingPathComponent(key)
    if let target, let copy = mapped(target, limit: 2 << 20),
      let mesh = try? ScanMesh(data: copy), mesh.faces.count <= faceLimit { return mesh }
    guard !Task.isCancelled, let bytes = try? Data(contentsOf: source, options: .alwaysMapped),
      let original = try? ScanMesh(data: bytes),
      let mesh = reduced(original) else { return nil }
    if let target, !Task.isCancelled {
      try? FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
      try? mesh.encoded().write(to: target, options: .atomic)
      // Deletion may have raced a reduction already reading the mapped mesh.
      if !FileManager.default.fileExists(atPath: source.path) { try? FileManager.default.removeItem(at: target) }
    }
    return mesh
  }

  /// Merge vertices on a grid, coarse enough that every remaining triangle fits. Leaving
  /// triangles out instead would tear holes. Keep an actual measured vertex per cell and
  /// retain ARKit room classes.
  static func reduced(_ input: ScanMesh, limit: Int = faceLimit) -> ScanMesh? {
    guard let first = input.vertices.first, !input.faces.isEmpty, limit > 0 else { return nil }
    if input.faces.count <= limit && input.vertices.count <= limit * 3 { return input }
    var low = first, high = first
    for v in input.vertices {
      for i in 0..<3 {
        low[i] = min(low[i], v[i])
        high[i] = max(high[i], v[i])
      }
    }
    let span = high - low
    let size = max(0.001, span.x, span.y, span.z)
    var cells: Float = 72
    // A surface has about cells^2 triangles, so two or three rounds settle it.
    for _ in 0..<12 {
      guard !Task.isCancelled, let faces = merged(input, low: low, scale: cells / size) else { return nil }
      // Very thin geometry may collapse entirely.
      if faces.isEmpty { break }
      if faces.count <= limit { return compact(input, faces) }
      cells *= min(0.9, 0.97 * (Float(limit) / Float(faces.count)).squareRoot())
    }
    // Only loose specks are left: no surface to tear.
    let count = min(limit, input.faces.count)
    return compact(input, (0..<count).map { input.faces[$0 * input.faces.count / count] })
  }

  /// Nil when cancelled.
  private static func merged(_ input: ScanMesh, low: SIMD3<Float>, scale: Float) -> [ScanMesh.Face]? {
    var cells = [SIMD3<Int32>: UInt32]()
    var remap = [UInt32]()
    remap.reserveCapacity(input.vertices.count)
    for v in input.vertices {
      let p = (v - low) * scale
      let cell = SIMD3(Int32(p.x), Int32(p.y), Int32(p.z))
      let index = cells[cell] ?? UInt32(remap.count)
      cells[cell] = index
      remap.append(index)
    }
    var faces = [ScanMesh.Face]()
    var seen = Set<SIMD3<UInt32>>()
    for (i, face) in input.faces.enumerated() {
      if i.isMultiple(of: 4096) && Task.isCancelled { return nil }
      let f = face.indices
      let a = remap[Int(f.x)], b = remap[Int(f.y)], c = remap[Int(f.z)]
      guard a != b, a != c, b != c else { continue }
      // The same triangle can start at any corner. Its winding still counts.
      let turn = a < b && a < c ? SIMD3(a, b, c) : b < c ? SIMD3(b, c, a) : SIMD3(c, a, b)
      if seen.insert(turn).inserted { faces.append(.init(turn, classification: face.classification)) }
    }
    return faces
  }

  private static func compact(_ input: ScanMesh, _ faces: [ScanMesh.Face]) -> ScanMesh {
    var mesh = ScanMesh(), used = [UInt32: UInt32]()
    for face in faces {
      var indices = face.indices
      for j in 0..<3 {
        let index = indices[j]
        if let existing = used[index] {
          indices[j] = existing
        } else {
          indices[j] = UInt32(mesh.vertices.count)
          used[index] = indices[j]
          mesh.vertices.append(input.vertices[Int(index)])
        }
      }
      mesh.faces.append(.init(indices, classification: face.classification))
    }
    return mesh
  }
}
