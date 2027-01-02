import Capture
import Foundation
import LiveSplat

enum ExpertTab: String, CaseIterable {
  case view = "View", measure = "Measure", time = "Time", events = "Events"
  case camera = "Camera", scan = "Scan", improve = "Improve", export = "Export"

  private static let testingPreference = "testing.expert"
  static let preference = LaunchMode.current.isUITest ? testingPreference : "place.expert"

  static func resetForTesting(_ mode: LaunchMode, defaults: UserDefaults = .standard) {
    if mode.resetCaptures { defaults.removeObject(forKey: testingPreference) }
  }

  static func available(view: Bool, mesh: Bool, time: Bool, events: Bool,
    camera: Bool, scan: Bool, improve: Bool, export: Bool) -> [Self] {
    allCases.filter {
      switch $0 {
      case .view: view
      case .measure: mesh
      case .time: time
      case .events: events
      case .camera: camera
      case .scan: scan
      case .improve: mesh && improve
      case .export: export
      }
    }
  }

  static func height(_ available: Double, full: Bool) -> Double {
    let half = 96 + ((available * 0.42 - 96) / 44).rounded() * 44
    return full ? max(0, available - 64) : min(max(184, half), available * 0.65)
  }
}

enum ViewAxis: String, CaseIterable {
  case top = "Top", front = "Front", side = "Side"

  func apply(to orbit: inout SplatOrbit) {
    orbit.pitch = self == .top ? .pi / 2 : 0
    orbit.yaw = self == .side ? .pi / 2 : 0
  }
}

/// ARKit is Y-up, measured in metres. Area is the plan area on XZ,
/// independent of floor slope and of the order around the perimeter.
struct MeshMeasure: Equatable {
  enum Mode: String, CaseIterable { case distance = "Distance", height = "Height", area = "Area" }
  private(set) var mode = Mode.distance
  private(set) var points = [SIMD3<Float>]()

  mutating func choose(_ next: Mode) {
    if next != mode { mode = next; clear() }
  }

  mutating func add(_ hit: SIMD3<Float>) {
    guard hit.x.isFinite, hit.y.isFinite, hit.z.isFinite else { return }
    if mode != .area && points.count == 2 { clear() }
    points.append(hit)
  }

  mutating func undo() { _ = points.popLast() }
  mutating func clear() { points.removeAll() }

  var value: Double? {
    guard points.count >= 2 else { return nil }
    let a = SIMD3<Double>(points[0]), d = SIMD3<Double>(points[1]) - a
    switch mode {
    case .distance: return sqrt(d.x * d.x + d.y * d.y + d.z * d.z)
    case .height: return abs(d.y)
    case .area:
      guard points.count >= 3 else { return nil }
      var twice = 0.0
      for i in 2..<points.count {
        let u = SIMD3<Double>(points[i - 1]) - a, v = SIMD3<Double>(points[i]) - a
        twice += u.x * v.z - u.z * v.x
      }
      return abs(twice) / 2
    }
  }

  var text: String? {
    value.map { String(format: "%.2f", $0) + (mode == .area ? " m²" : " m") }
  }
}

struct ExpertFiles: Sendable {
  let id: String
  var photos: Int?
  var bytes: UInt64?
  var exports: [URL] = []

  init(_ row: CaptureRow, modelReady: Bool, cached: URL?) {
    id = row.id
    let local = row.local
    guard !local.interrupted, !row.saving else { return }
    if let manifest = local.manifest {
      let stills = manifest.files.filter { $0.path.hasPrefix("still_") && $0.path.hasSuffix(".jpg") }
      if !stills.isEmpty { photos = stills.count }
      var size: UInt64 = 0
      for file in manifest.files {
        let sum = size.addingReportingOverflow(file.bytes)
        if sum.overflow { size = 0; break }
        size = sum.partialValue
      }
      if size > 0 { bytes = size }
    }
    if bytes == nil { bytes = StoredScan.read(local.directory)?.bytes }
    let files = ScanSidecars(capture: local.directory)
    let candidates: [URL?] = [files.meshURL, modelReady ? files.model : nil,
      local.phoneSplat?.url(for: local), cached, row.video]
    exports = Self.existing(candidates.compactMap { $0 })
  }

  static func existing(_ files: [URL]) -> [URL] {
    var seen = Set<URL>()
    return files.filter { url in
      guard url.isFileURL, seen.insert(url).inserted,
        let info = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
        info.isRegularFile == true, info.isSymbolicLink != true, (info.fileSize ?? 0) > 0 else { return false }
      return true
    }
  }
}

extension PlaceViewer {
  enum Pick { case measure, improve }

  func tool(_ next: ExpertTab?) {
    let nextPick: Pick? = next == .measure ? .measure : next == .improve ? .improve : nil
    if nextPick != nil, choices.contains(.mesh), layer(available: choices) != .mesh { select(.mesh) }
    picking = nextPick
  }

  func picked(_ point: SIMD3<Float>) {
    switch picking {
    case .measure: measurement.add(point)
    case .improve: area = point
    case nil: break
    }
  }

  var markers: [SIMD3<Float>] {
    switch picking {
    case .measure: measurement.points
    case .improve: area.map { [$0] } ?? []
    case nil: []
    }
  }
}

struct ExpertOffer: Equatable {
  let scene: UUID
  let scan: String
  let options: [ImproveOption]

  init?(scene: UUID, scan: String, progress: ScanProgress, options: [ImproveOption]) {
    guard progress.step == "ready" else { return nil }
    if let job = progress.improve, !["ready", "failed"].contains(job.step) { return nil }
    let areas = options.filter { $0.needsFocus == true }
    guard !areas.isEmpty else { return nil }
    self.scene = scene
    self.scan = scan
    self.options = areas
  }
}

extension PlaceViewer.Layer {
  func name(model: Bool) -> String {
    switch self {
    case .mesh: "Mesh"
    case .phone: "Model · Phone"
    case .splat: "Real · Phone"
    case .cloud: model ? "Model" : "Real"
    case .place: "Textured"
    }
  }
}
