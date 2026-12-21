import Foundation
import LiveLink
#if os(iOS)
  import Observation
#endif

enum ScanPreferences {
  static let quality = "hex.scan.quality"
  static let improve = "hex.scan.improve"
  static let stream = "hex.scan.stream"
  static let join = "hex.scan.autoJoin"
  static let voice = "hex.ask.enabled"

  static func enabled(_ key: String, in defaults: UserDefaults = .standard) -> Bool {
    defaults.object(forKey: key) == nil || defaults.bool(forKey: key)
  }
  static func build(in defaults: UserDefaults = .standard) -> ScanBuild {
    let quality = defaults.string(forKey: quality).flatMap(ScanQuality.init(rawValue:)) ?? .fast
    return ScanBuild(quality: quality, keepImproving: defaults.bool(forKey: improve))
  }
}

extension ScanQuality {
  // ScanQuality.price is the live product estimate. There is no cloud ETA before submission.
  var minutes: Int {
    switch self {
    case .fast: 2
    case .high: 8
    case .max: 25
    }
  }
  func remaining(fraction: Double, seconds: Double? = nil) -> String {
    let estimate = seconds ?? Double(minutes * 60) * (1 - fraction)
    guard estimate.isFinite, (0...86400).contains(estimate) else { return "—" }
    let total = Int(ceil(estimate))
    return String(format: "%d:%02d", total / 60, total % 60)
  }
}

/// Admission and Stop can finish in either order. Keep membership outside the immutable archive.
struct ScanVisit: Codable, Sendable {
  let sceneID: UUID?
  var name: String?
  var quality: ScanQuality?

  private static let lock = NSLock()
  private static func url(_ directory: URL) -> URL {
    ScanSidecars(capture: directory).directory.appendingPathComponent("place.json")
  }
  static func read(_ directory: URL) -> Self? {
    // Old recordings can have a per-scan scene, or no association at all.
    // Never infer membership from the site's GPS, display name or capture UUID.
    struct Legacy: Decodable {
      var sceneId, sceneID, placeId: UUID?
      var name: String?
    }
    let decoder = JSONDecoder()
    let path = url(directory)
    let data = try? ScanMetadata.read(path, limit: 64 << 10)
    let visit = data.flatMap { try? decoder.decode(Self.self, from: $0) }
    if visit?.sceneID != nil { return visit }
    for file in [path, directory.appendingPathComponent("place.json"),
      directory.appendingPathComponent("capture-info.json")] {
      guard let bytes = try? ScanMetadata.read(file, limit: 64 << 10),
        let old = try? decoder.decode(Legacy.self, from: bytes),
        let scene = old.sceneId ?? old.sceneID ?? old.placeId else { continue }
      return Self(sceneID: scene, name: visit?.name ?? old.name, quality: visit?.quality)
    }
    return visit
  }
  func save(_ directory: URL) throws {
    try Self.lock.withLock {
      let file = Self.url(directory)
      let previous = Self.read(directory)
      let value = Self(sceneID: sceneID ?? previous?.sceneID, name: name ?? previous?.name,
        quality: quality ?? previous?.quality)
      try FileManager.default.createDirectory(at: file.deletingLastPathComponent(),
        withIntermediateDirectories: true)
      try JSONEncoder().encode(value).write(to: file, options: .atomic)
    }
  }
}

struct ScanPlace: Identifiable, Sendable {
  enum ID: Hashable, Sendable { case scene(UUID), single(String) }
  let id: ID
  let latest: CaptureRow
  private(set) var scans: [CaptureRow]

  // Visible tiles already poll the newest visit. A previous visit can still be
  // training after its place has been scanned again.
  var olderBuilds: [CaptureRow] {
    scans.dropFirst().filter { row in
      guard !row.local.interrupted, !row.cloudReady, row.local.upload?.uploadComplete == true,
        row.remote?.label.hasPrefix("Failed") != true else { return false }
      return row.local.upload?.jobID != nil || row.visit?.quality == .high || row.visit?.quality == .max
    }
  }

  mutating func refreshOlder(_ row: CaptureRow) {
    guard row.placeID == id, row.id != latest.id,
      let index = scans.firstIndex(where: { $0.id == row.id }) else { return }
    scans[index] = row
  }

  var name: String { latest.placeName }
  static func grouped(_ captures: [CaptureRow]) -> [Self] {
    let ordered = captures.sorted { $0.date == $1.date ? $0.id < $1.id : $0.date > $1.date }
    let groups = Dictionary(grouping: ordered, by: \.placeID)
    return ordered.compactMap { row in
      guard let scans = groups[row.placeID], scans.first?.id == row.id else { return nil }
      return Self(id: row.placeID, latest: row, scans: scans)
    }
  }
}

extension CaptureRow {
  var placeID: ScanPlace.ID { visit?.sceneID.map(ScanPlace.ID.scene) ?? .single(id) }
  var placeName: String {
    if let title = visit?.name, !title.isEmpty, title != "iPhone scan" { return title }
    return name
  }
}

enum RecordingChip: Equatable {
  case hidden, live, reconnecting, paused
  init(phase: CapturePhase, streaming: Bool?) {
    if phase.isPaused { self = .paused }
    else if !phase.preservesSession || streaming == nil { self = .hidden }
    else { self = streaming == true ? .live : .reconnecting }
  }
}

/// A late publish or disconnect belongs to the old recording, never its successor.
#if os(iOS)
  @Observable
#endif
@MainActor final class RoomActivity {
  static let shared = RoomActivity()
  private(set) var scanID: UUID?
  private(set) var sceneID: UUID?
  private(set) var suggestionName: String?
  func suggest(_ id: UUID, scene: UUID) {
    guard id == scanID else { return }
    suggestionName = UserDefaults.standard.string(forKey: "hex.place." + scene.uuidString)
  }
  private(set) var streaming: Bool?
  var liveScene: UUID? { streaming == true ? sceneID : nil }

  func begin(_ id: UUID?) {
    scanID = id
    sceneID = nil
    suggestionName = nil
    streaming = nil
  }
  func update(_ id: UUID, streaming: Bool, scene: UUID? = nil) {
    guard id == scanID else { return }
    if let scene { sceneID = scene }
    self.streaming = streaming
  }
}

enum BuildState: Equatable, Sendable {
  case pending, running(Double), ready, failed

  init(capture: CaptureRow, job: ModelJob?) {
    if capture.local.interrupted { self = .failed; return }
    if let job, job.phase == .running || job.phase == .queued {
      self = .running(job.progress)
    } else if capture.cloudReady {
      self = .ready
    } else if let progress = capture.modelProgress {
      self = progress.failure == nil ? .running(Double(progress.percent) / 100) : .failed
    } else if capture.remote?.label.hasPrefix("Failed") == true || job?.phase == .failed {
      self = .failed
    } else if let remote = capture.remote, remote.jobs?.isEmpty == false {
      self = .running(Double(remote.trainingPercent ?? 0) / 100)
    } else if job?.phase == .ready || capture.local.phoneSplat != nil {
      self = .ready
    } else if let quality = capture.visit?.quality, quality != .fast {
      self = .running(0)
    } else {
      self = .pending
    }
  }
  var progress: Double? {
    if case .running(let fraction) = self { return fraction }
    return nil
  }
}

enum ScanStorage {
  static func bytes(at root: URL) -> Int64 {
    var total: Int64 = 0
    let keys: Set<URLResourceKey> = [.isRegularFileKey, .fileSizeKey, .isSymbolicLinkKey]
    for name in ["Captures", "ScanData", "PhoneResults", "Uploads", "Quarantine", "DiscardedScans"] {
      guard let files = FileManager.default.enumerator(at: root.appendingPathComponent(name),
        includingPropertiesForKeys: Array(keys)) else { continue }
      for case let file as URL in files {
        if Task.isCancelled { return total }
        guard let info = try? file.resourceValues(forKeys: keys),
          info.isRegularFile == true, info.isSymbolicLink != true else { continue }
        total += Int64(info.fileSize ?? 0)
      }
    }
    return total
  }
}
