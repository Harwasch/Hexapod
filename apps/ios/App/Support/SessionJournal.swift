import Capture
import Foundation
import LiveSplat

struct SessionSpan: Codable, Sendable {
  let offset, bytes: Int
}

enum SessionEvent: Codable, Sendable {
  case start(device: String, model: Bool, video: Bool, date: Date)
  case engine(ModelEngine)
  case area(state: String, shots: Int, feedback: [String])
  case original(String)
  case areaSample(index: Int, session: UUID, pass: Int?, gravity: SIMD3<Double>?, date: Date, depth: Bool)
  case calibration(index: Int, exif: LensMetadata)
  case meshEnabled(Bool)
  case frame(index: Int, time: Double)
  case drops(depth: Int, backpressure: Int)
  case skipped(time: Double, reason: String)
  case anchors(time: Double, changed: [UUID: MeshPose], removed: [UUID])
  case mesh(time: Double, anchor: UUID, ply: SessionSpan)
  case request(StillRequest, cells: Int, prediction: Double?, surfaces: SessionSpan?)
  case sensor(time: Double, rejectedJPEG: SessionSpan?, width: Int, height: Int,
    depth: SessionSpan?, confidence: SessionSpan?)
  case result(StillResult)
  case finish
  case saving
  case saved
  case error(stage: String, code: String)
  case reconstruction(stage: String, outcome: String?)
  case upload(String)
  case limit(String)
  /// About once a second while the mesh worker runs: processed frames per second and the
  /// mean worker milliseconds per frame, against scan time, to see slowdown as scans grow.
  case perf(time: Double, fps: Double, ms: Double, anchors: Int, vertices: Int)
}

struct SessionRecord: Codable {
  let version: Int
  /// Seconds since the scan began. Rows from builds before 2026-12-27 carry raw device `uptime`.
  var elapsed: Double?
  var uptime: Double?
  let event: SessionEvent

  init(version: Int = 1, elapsed: Double?, uptime: Double? = nil, event: SessionEvent) {
    self.version = version
    self.elapsed = elapsed
    self.uptime = uptime
    self.event = event
  }

  static func line(_ event: SessionEvent, elapsed: Double) throws -> Data {
    let record = Self(elapsed: max(0, (elapsed * 1000).rounded() / 1000), event: event)
    var data = try JSONEncoder().encode(record)
    data.append(10)
    return data
  }
}

/// File handles never leave the lock. No retained frames or unbounded async
/// backlog. Large payloads are written BEFORE their JSON commit records.
final class SessionJournal: @unchecked Sendable {
  static let logLimit = 32 << 20
  static let meshLimit = 256 << 20
  static let surfaceLimit = 256 << 20
  private let lock = NSLock()
  private let log, binary: FileHandle?
  private let required: Bool
  private let shutters: FileHandle?
  private var total = 0, meshBytes = 0, surfaceBytes = 0
  private var limited = Set<String>()
  private var failure: (any Error)?
  private var surfaced = false
  private let budget: Int
  private let directory: URL
  /// Device uptime when the scan began; every row is stamped relative to it.
  private let began = ProcessInfo.processInfo.systemUptime

  init(_ directory: URL, device: String, model: Bool, video: Bool,
    engine: ModelEngine = .triangles, budget: Int = SessionJournal.logLimit) throws
  {
    self.directory = directory
    func open(_ name: String) throws -> FileHandle {
      let url = directory.appendingPathComponent(name)
      try Data().write(to: url, options: .withoutOverwriting)
      return try FileHandle(forWritingTo: url)
    }
    // The pipeline requires the journal pair only for Area originals.
    required = engine == .area
    var openFailure: (any Error)?
    func optionalFile(_ name: String) -> FileHandle? {
      do { return try open(name) }
      catch { openFailure = error; return nil }
    }
    log = optionalFile("session.jsonl")
    binary = optionalFile("session.bin")
    if required, let openFailure { throw openFailure }
    failure = openFailure
    shutters = model ? optionalFile("shutters.bin") : nil
    self.budget = budget
    record(.start(device: device, model: model, video: video, date: Date()))
    if model { record(.engine(engine)) }
    if model && shutters == nil, let openFailure {
      Self.note(.error(stage: "shutters.bin", code: ModelDiagnostics.reason(openFailure)), in: directory)
    }
    if required { try check() }
  }

  private func check() throws { try lock.withLock { if let failure { throw failure } } }

  func discardInterruptedEmpty(interrupted: Bool, frames: Int, stills: Int,
    cancelVideo: () -> Void = {}) throws -> Bool {
    guard interrupted, frames == 0, stills == 0 else { return false }
    record(.skipped(time: ProcessInfo.processInfo.systemUptime, reason: "interrupted, nothing recorded"))
    try? seal()
    cancelVideo()
    let discarded = directory.deletingLastPathComponent().deletingLastPathComponent()
      .appendingPathComponent("DiscardedScans/\(directory.lastPathComponent)")
    try FileManager.default.createDirectory(at: discarded.deletingLastPathComponent(), withIntermediateDirectories: true)
    try FileManager.default.moveItem(at: directory, to: discarded)
    return true
  }

  private func append(_ event: SessionEvent) throws {
    let data = try SessionRecord.line(event, elapsed: ProcessInfo.processInfo.systemUptime - began)
    guard total + data.count <= budget else { return }
    guard let log else { throw CaptureError.invalidFile }
    try log.write(contentsOf: data)
    total += data.count
  }

  private func limit(_ stream: String) throws {
    if limited.insert(stream).inserted { try append(.limit(stream)) }
  }

  func record(_ event: SessionEvent) {
    let first: (any Error)? = lock.withLock {
      do {
        switch event {
        case .frame, .skipped, .anchors, .mesh, .perf:
          if total >= budget * 3 / 4 { try limit("samples"); return nil }
        default: break
        }
        try append(event)
      } catch { failure = error }
      guard let failure, !surfaced else { return nil }
      surfaced = true
      return failure
    }
    // Capture continues without replay data; the continuation says why, once.
    if let first { Self.note(.error(stage: "journal", code: ModelDiagnostics.reason(first)), in: directory) }
  }

  var canSnapshot: Bool {
    lock.withLock { failure == nil && !limited.contains("mesh") && !limited.contains("samples") }
  }

  func snapshot(time: Double, anchor: UUID, mesh: ScanMesh) {
    guard canSnapshot else { return }
    let data = mesh.encoded()
    lock.withLock {
      do {
        guard meshBytes + data.count <= Self.meshLimit else { try limit("mesh"); return }
        let span = SessionSpan(offset: meshBytes + surfaceBytes, bytes: data.count)
        guard let binary else { throw CaptureError.invalidFile }
        try binary.write(contentsOf: data)
        meshBytes += data.count
        try append(.mesh(time: time, anchor: anchor, ply: span))
      } catch { failure = error }
    }
  }

  func request(_ request: StillRequest, cells: Int, surfaces: [ScanSurface]) {
    // UUID bytes, then six little-endian Float32s, with no SIMD padding.
    var data = Data()
    if lock.withLock({ failure == nil && !limited.contains("surfaces") }) {
      data.reserveCapacity(surfaces.count * 40)
      for hit in surfaces {
        withUnsafeBytes(of: hit.anchor.uuid) { data.append(contentsOf: $0) }
        for vector in [hit.point, hit.normal] {
          for axis in 0..<3 {
            withUnsafeBytes(of: vector[axis].bitPattern.littleEndian) { data.append(contentsOf: $0) }
          }
        }
      }
    }
    lock.withLock {
      do {
        var span: SessionSpan?
        if let binary, surfaceBytes + data.count <= Self.surfaceLimit && !limited.contains("surfaces") {
          span = SessionSpan(offset: meshBytes + surfaceBytes, bytes: data.count)
          try binary.write(contentsOf: data)
          surfaceBytes += data.count
        } else { try limit("surfaces") }
        try append(.request(request, cells: cells, prediction: request.prediction, surfaces: span))
      } catch { failure = error }
    }
  }

  // Raw shutter payloads stay separate from the bounded diagnostic log
  // and from the quality-filtered set the cloud recipe consumes.
  func sensor(time: Double, rejectedJPEG: Data?, width: Int, height: Int,
    depth: Data?, confidence: Data?) throws
  {
    try lock.withLock {
      guard let shutters else { throw CaptureError.invalidFile }
      func store(_ data: Data?) throws -> SessionSpan? {
        guard let data else { return nil }
        let offset = try shutters.offset()
        guard offset + UInt64(data.count) < 8_589_934_592 else { throw CaptureError.invalidFile }
        try shutters.write(contentsOf: data)
        return SessionSpan(offset: Int(offset), bytes: data.count)
      }
      try append(.sensor(time: time, rejectedJPEG: store(rejectedJPEG), width: width, height: height,
        depth: store(depth), confidence: store(confidence)))
    }
  }

  func optional(_ stage: String, _ write: () throws -> Void) {
    do { try write() }
    catch {
      let code = ModelDiagnostics.reason(error)
      record(.error(stage: stage, code: code))
      // Without a working log, keep the omission visible in the local continuation.
      if lock.withLock({ failure != nil }) { Self.note(.error(stage: stage, code: code), in: directory) }
    }
  }

  func saveDetails(_ details: CaptureDetails, bundle: CaptureBundleWriter) {
    optional("capture-info.json") {
      do {
        let data = try JSONEncoder().encode(details)
        guard data.count <= 64 << 10 else { throw CaptureError.invalidFile }
        try data.write(to: directory.appendingPathComponent("capture-info.json"), options: .atomic)
      } catch { bundle.omit(.details); throw error }
    }
  }

  func location(_ fix: CaptureLocation, bundle: CaptureBundleWriter) {
    guard fix.isValid else { record(.error(stage: "location", code: "invalid")); return }
    optional("location") {
      do { try bundle.appendLocation(fix) }
      catch { bundle.omit(.location); throw error }
    }
  }

  /// The manifest is the commit point. Failures remain local and retain
  /// the entire folder, including payloads outside the last complete row.
  @discardableResult func publish(_ bundle: CaptureBundleWriter, model: Bool, video: Bool,
    failure: (any Error)? = nil) throws -> CaptureManifest
  {
    if model && shutters == nil { bundle.omit(.shutters) }
    do { try seal() }
    catch {
      if required { throw error }
      bundle.omit(.session)
      bundle.omit(.binary)
      bundle.omit(.shutters)
      Self.note(.error(stage: "replayOmitted", code: ModelDiagnostics.reason(error)), in: directory)
    }
    if let failure { throw failure }
    let manifest = try bundle.finish(model: model, video: video) { error in
      Self.note(.error(stage: "location", code: ModelDiagnostics.reason(error)), in: self.directory)
    }
    Self.note(.saved, in: bundle.directory)
    return manifest
  }

  private var sealed = false
  func seal() throws {
    try lock.withLock {
      if sealed { return }
      do {
        if let failure { throw failure }
        try append(.saving)
        for file in [shutters, binary, log].compactMap({ $0 }) {
          try file.synchronize()
          try file.close()
        }
        sealed = true
      } catch {
        try? shutters?.close()
        try? binary?.close()
        try? log?.close()
        throw error
      }
    }
  }

  // These events happen after inventory publication. The local continuation
  // must never invalidate manifest sizes or alter a resumable archive.
  private static let tailLock = NSLock()

  // appendTail trims an interrupted last row. Save its bytes before any recovery note.
  static func preserveLifecycle(in directory: URL, evidence: URL) throws {
    try tailLock.withLock {
      let source = directory.appendingPathComponent("lifecycle.jsonl")
      let copy = evidence.appendingPathComponent("lifecycle.jsonl")
      guard try VideoRecovery.attributes(copy) == nil,
        let info = try VideoRecovery.attributes(source), info[.type] as? FileAttributeType == .typeRegular
      else { return }
      try FileManager.default.createDirectory(at: evidence, withIntermediateDirectories: true)
      try Data(contentsOf: source, options: .mappedIfSafe).write(to: copy, options: .atomic)
    }
  }

  static func note(_ event: SessionEvent, in directory: URL) {
    guard FileManager.default.fileExists(atPath: directory.path) else { return }
    do { try appendTail(event, in: directory, durable: false) }
    catch { NSLog("Could not append scan lifecycle") }
  }

  // Old scans may predate session.jsonl. Always create its local continuation.
  static func reconstruction(in directory: URL, outcome: String? = nil) throws {
    let stage = outcome == nil ? "reconstruction-started" : "reconstruction-ended"
    try appendTail(.reconstruction(stage: stage, outcome: outcome), in: directory, durable: true)
  }

  private static let tailLimit = 1 << 20

  private static func appendTail(_ event: SessionEvent, in directory: URL, durable: Bool) throws {
    try tailLock.withLock {
      let url = directory.appendingPathComponent("lifecycle.jsonl")
      if !FileManager.default.fileExists(atPath: url.path) {
        try Data().write(to: url, options: .withoutOverwriting)
      }
      let info = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true else { throw CaptureError.invalidFile }
      let file = try FileHandle(forUpdating: url)
      defer { try? file.close() }
      var end = try file.seekToEnd()
      guard end <= tailLimit else { throw CaptureError.invalidFile }
      if end > 0 {
        try file.seek(toOffset: end - 1)
        if try file.read(upToCount: 1)?.first != 10 {
          // Discard only an uncommitted fragment left by a killed writer.
          try file.seek(toOffset: 0)
          let data = try file.read(upToCount: tailLimit) ?? Data()
          end = UInt64((data.lastIndex(of: 10) ?? -1) + 1)
          try file.truncate(atOffset: end)
        }
      }
      // Later lifecycle rows may come after a relaunch: time them from the scan folder's birth.
      let born = try? directory.resourceValues(forKeys: [.creationDateKey]).creationDate
      let line = try SessionRecord.line(event, elapsed: born.map { Date().timeIntervalSince($0) } ?? 0)
      // Don't let upload chatter displace the outcome of a running build.
      let reserve: Int
      if case .reconstruction(_, .some) = event { reserve = 0 } else { reserve = 512 }
      guard Int(end) + line.count + reserve <= tailLimit else {
        if durable { throw CaptureError.incomplete }
        return
      }
      try file.seek(toOffset: end)
      try file.write(contentsOf: line)
      if durable { try file.synchronize() }
    }
  }

  static func replayOmitted(in directory: URL) -> Bool {
    let url = directory.appendingPathComponent("lifecycle.jsonl")
    guard let data = tailLock.withLock({ try? ScanMetadata.read(url, limit: tailLimit) }) else { return false }
    return data.split(separator: 10).contains { line in
      guard let record = try? JSONDecoder().decode(SessionRecord.self, from: line),
        case .error("replayOmitted", _) = record.event else { return false }
      return true
    }
  }

  static func reconstructionInterrupted(in directory: URL) -> Bool {
    let url = directory.appendingPathComponent("lifecycle.jsonl")
    guard let data = tailLock.withLock({ try? ScanMetadata.read(url, limit: tailLimit) }),
      var end = data.lastIndex(of: 10) else { return false }
    let decoder = JSONDecoder()
    while end > data.startIndex {
      let start = (data[..<end].lastIndex(of: 10) ?? -1) + 1
      defer { end = start - 1 }
      guard let row = try? decoder.decode(SessionRecord.self, from: data[start..<end]),
        row.version == 1, case .reconstruction(let stage, let outcome) = row.event else { continue }
      if stage == "reconstruction-started" { return true }
      if stage == "reconstruction-ended", outcome != nil { return false }
    }
    return false
  }
}

/// Active directories are excluded while a foreground resume enumerates
/// Captures. A process restart naturally releases all reservations.
final class RecordingDirectories: @unchecked Sendable {
  static let shared = RecordingDirectories()
  private let lock = NSLock()
  private var paths = Set<String>()
  private var choosing = 0
  var hasActive: Bool { lock.withLock { choosing > 0 || !paths.isEmpty } }

  /// Root selection can finish a pending move. Never hold the inventory lock
  /// and this lock together while resolving the path.
  func reserve(root: () -> URL) -> URL {
    lock.withLock { choosing += 1 }
    let directory = root().appendingPathComponent(UUID().uuidString)
    lock.withLock {
      paths.insert(directory.path)
      choosing -= 1
    }
    return directory
  }

  func begin(_ url: URL) { lock.withLock { _ = paths.insert(url.path) } }
  func end(_ url: URL) { lock.withLock { _ = paths.remove(url.path) } }
  func contains(_ url: URL) -> Bool { lock.withLock { paths.contains(url.path) } }
}

extension SessionJournal {
  /// Consume one committed row at a time. An interrupted writer may leave a
  /// partial last line. Only mesh salvage may use the prefix before an error.
  static func read(in directory: URL, visit: (SessionRecord) -> Void) throws {
    let data = try ScanMetadata.read(directory.appendingPathComponent("session.jsonl"), limit: logLimit)
    let decoder = JSONDecoder()
    var start = data.startIndex
    while start < data.endIndex {
      guard let end = data[start...].firstIndex(of: 10), end > start else { throw CaptureError.incomplete }
      let record = try decoder.decode(SessionRecord.self, from: data[start..<end])
      guard record.version == 1 else { throw CaptureError.unsupported }
      if case .mesh(_, _, let span) = record.event {
        guard (1...ScanMesh.maximumEncodedBytes).contains(span.bytes),
          (0...(meshLimit + surfaceLimit - span.bytes)).contains(span.offset)
        else { throw CaptureError.invalidFile }
      }
      visit(record)
      start = end + 1
    }
  }

  /// Recover a useful viewer sidecar from the last complete snapshot for
  /// each surviving anchor. Never "repair" or overwrite the raw evidence.
  static func recoverMesh(in directory: URL) throws {
    let sidecars = ScanSidecars(capture: directory)
    guard !FileManager.default.fileExists(atPath: sidecars.meshURL.path) else { return }
    var poses: [UUID: MeshPose] = [:], spans: [UUID: SessionSpan] = [:]
    do {
      try read(in: directory) { record in
        switch record.event {
        case .anchors(_, let changed, let removed):
          poses.merge(changed) { _, new in new }
          for id in removed { poses[id] = nil; spans[id] = nil }
        case .mesh(_, let id, let span): spans[id] = span
        default: break
        }
      }
    } catch { NSLog("Stopped journal recovery at invalid record: %@", ModelDiagnostics.reason(error)) }
    guard !spans.isEmpty else { return }
    let binary = try FileHandle(forReadingFrom: directory.appendingPathComponent("session.bin"))
    defer { try? binary.close() }
    let length = try binary.seekToEnd()
    var remaining = meshLimit
    var combined = ScanMesh()
    for (id, span) in spans {
      guard let pose = poses[id], span.bytes <= remaining,
        UInt64(span.offset + span.bytes) <= length else { continue }
      remaining -= span.bytes
      try binary.seek(toOffset: UInt64(span.offset))
      guard let data = try binary.read(upToCount: span.bytes), data.count == span.bytes,
        var mesh = try? ScanMesh(data: data), combined.vertices.count + mesh.vertices.count <= 2_000_000,
        combined.faces.count + mesh.faces.count <= 4_000_000 else { continue }
      mesh.vertices = mesh.vertices.map(pose.position)
      combined.append(mesh)
    }
    if !combined.faces.isEmpty {
      try FileManager.default.createDirectory(at: sidecars.directory, withIntermediateDirectories: true)
      try combined.encoded().write(to: sidecars.meshURL, options: .atomic)
    }
  }
}
