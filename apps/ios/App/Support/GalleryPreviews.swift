import Foundation
import LiveSplat

struct GalleryRequest: Hashable, Sendable {
  let id: ScanPlace.ID
  let directories: [URL]

  init(_ place: ScanPlace) {
    id = place.id
    directories = place.scans.compactMap {
      $0.saving || $0.local.quarantined ? nil : $0.local.directory
    }
  }

  // Start the hero even if the grid's visibility callbacks arrive first.
  static func ordered(_ places: [ScanPlace], visible: Set<ScanPlace.ID>) -> [Self] {
    places.compactMap { place in
      guard place.id == places.first?.id || visible.contains(place.id) else { return nil }
      let request = Self(place)
      return request.directories.isEmpty ? nil : request
    }
  }
}

enum GalleryCamera {
  static let focal: Float = 1.9

  static func orbit(_ vertices: [SIMD3<Float>]) -> SplatOrbit {
    var low = vertices.first ?? .zero, high = low
    for point in vertices {
      for i in 0..<3 {
        low[i] = min(low[i], point[i])
        high[i] = max(high[i], point[i])
      }
    }
    let d = high - low
    let radius = max(0.15, sqrt(d.x * d.x + d.y * d.y + d.z * d.z) / 2)
    var camera = SplatOrbit()
    camera.center = (low + high) / 2
    camera.pitch = 0.45
    camera.yaw = 0.45
    camera.distance = radius * sqrt(1 + focal * focal) * 1.04
    return camera
  }
}

extension GalleryCamera {
  /// The same view of a room as `orbit`, as close as every given point allows.
  static func fit(_ points: [SIMD3<Float>], yaw: Float? = nil) -> SplatOrbit {
    var camera = orbit(points)
    if let yaw { camera.yaw = yaw }
    guard !points.isEmpty else { return camera }
    let p = camera.pose
    let right = SIMD3(p[0], p[4], p[8]), up = SIMD3(p[1], p[5], p[9]), back = SIMD3(p[2], p[6], p[10])
    func dot(_ a: SIMD3<Float>, _ b: SIMD3<Float>) -> Float { (a * b).sum() }
    // Centre what is seen, not the box: a room looks lower than it is from above.
    func middle(_ axis: SIMD3<Float>) -> Float {
      let along = points.map { dot($0, axis) }
      return ((along.min() ?? 0) + (along.max() ?? 0)) / 2
    }
    let depth = dot(camera.center, back)
    camera.center = right * middle(right)
    camera.center += up * middle(up)
    camera.center += back * depth
    var distance: Float = 0.15
    for point in points {
      let offset = point - camera.center
      let reach = max(abs(dot(offset, right)), abs(dot(offset, up)))
      distance = max(distance, dot(offset, back) + 1.04 * focal * reach)
    }
    camera.distance = distance
    return camera
  }
}

/// No suspension between lookup, drawing and publication. Even two galleries
/// or a cancelled scroll followed by a new request share one render at a time.
actor GalleryPreviews {
  static let shared = GalleryPreviews()
  private var recent: [(id: String, file: URL, bytes: Data)] = []

  func forget(_ id: String, cache: URL) {
    let folder = cache.appendingPathComponent(ScanPreviewGeometry.folder)
    recent.removeAll { $0.id == id && $0.file.deletingLastPathComponent().path == folder.path }
  }

  func picture(_ directories: [URL], cache: URL, canDraw: Bool = true,
    draw: @Sendable (ScanMesh) -> Data?) -> Data? {
    let fm = FileManager.default
    let folder = cache.appendingPathComponent(ScanPreviewGeometry.folder)
    for directory in directories {
      guard !Task.isCancelled else { return nil }
      guard fm.fileExists(atPath: directory.path), let version = ScanPreviewGeometry.version(directory) else { continue }
      let file = folder.appendingPathComponent(version + ".png")
      if let hit = recent.first(where: { $0.file == file }) { return hit.bytes }
      let bytes: Data
      if let saved = ScanPreviewGeometry.mapped(file, limit: 2 << 20) {
        bytes = saved
      } else {
        guard canDraw else { return nil }
        guard let mesh = ScanPreviewGeometry.cachedMesh(directory: directory, cache: cache),
          !Task.isCancelled, let rendered = draw(mesh) else { continue }
        bytes = rendered
        try? fm.createDirectory(at: folder, withIntermediateDirectories: true)
        try? bytes.write(to: file, options: .atomic)
      }
      // A deletion or replacement can race the GPU finishing a frame.
      guard fm.fileExists(atPath: directory.path), ScanPreviewGeometry.version(directory) == version else {
        try? fm.removeItem(at: file)
        continue
      }
      recent.append((directory.lastPathComponent, file, bytes))
      if recent.count > 12 { recent.removeFirst() }
      return bytes
    }
    return nil
  }
}
