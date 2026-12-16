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
  case upload(String)
  case limit(String)
}

struct SessionRecord: Codable {
  let version: Int
  let uptime: Double
  let event: SessionEvent

  static func line(_ event: SessionEvent) throws -> Data {
    let record = Self(version: 1, uptime: ProcessInfo.processInfo.systemUptime, event: event)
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
  private let log, binary: FileHandle
  private let shutters: FileHandle?
  private var total = 0, meshBytes = 0, surfaceBytes = 0
  private var limited = Set<String>()
  private var failure: (any Error)?
  private let budget: Int

  init(_ directory: URL, device: String, model: Bool, video: Bool,
    engine: ModelEngine = .triangles, budget: Int = SessionJournal.logLimit) throws
  {
    func open(_ name: String) throws -> FileHandle {
      let url = directory.appendingPathComponent(name)
      try Data().write(to: url, options: .withoutOverwriting)
      return try FileHandle(forWritingTo: url)
    }
    log = try open("session.jsonl")
    binary = try open("session.bin")
    shutters = model ? try open("shutters.bin") : nil
    self.budget = budget
    record(.start(device: device, model: model, video: video, date: Date()))
    if model { record(.engine(engine)) }
    try check()
  }

  func check() throws { try lock.withLock { if let failure { throw failure } } }

  private func append(_ event: SessionEvent) throws {
    let data = try SessionRecord.line(event)
    guard total + data.count <= budget else { return }
    try log.write(contentsOf: data)
    total += data.count
  }

  private func limit(_ stream: String) throws {
    if limited.insert(stream).inserted { try append(.limit(stream)) }
  }

  func record(_ event: SessionEvent) {
    lock.withLock {
      do {
        switch event {
        case .frame, .skipped, .anchors, .mesh:
          if total >= budget * 3 / 4 { try limit("samples"); return }
        default: break
        }
        try append(event)
      } catch { failure = error }
    }
  }

  var canSnapshot: Bool {
    lock.withLock { !limited.contains("mesh") && !limited.contains("samples") }
  }

  func snapshot(time: Double, anchor: UUID, mesh: ScanMesh) {
    guard canSnapshot else { return }
    let data = mesh.encoded()
    lock.withLock {
      do {
        guard meshBytes + data.count <= Self.meshLimit else { try limit("mesh"); return }
        let span = SessionSpan(offset: meshBytes + surfaceBytes, bytes: data.count)
        try binary.write(contentsOf: data)
        meshBytes += data.count
        try append(.mesh(time: time, anchor: anchor, ply: span))
      } catch { failure = error }
    }
  }

  func request(_ request: StillRequest, cells: Int, surfaces: [ScanSurface]) {
    // UUID bytes, then six little-endian Float32s, with no SIMD padding.
    var data = Data()
    if lock.withLock({ !limited.contains("surfaces") }) {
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
        if surfaceBytes + data.count <= Self.surfaceLimit && !limited.contains("surfaces") {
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

  /// The manifest is the commit point. Failures remain local and retain
  /// the entire folder, including payloads outside the last complete row.
  @discardableResult func publish(_ bundle: CaptureBundleWriter, model: Bool, video: Bool,
    failure: (any Error)? = nil) throws -> CaptureManifest
  {
    try seal()
    if let failure { throw failure }
    let manifest = try bundle.finish(model: model, video: video)
    Self.note(.saved, in: bundle.directory)
    return manifest
  }

  func seal() throws {
    try lock.withLock {
      if let failure { throw failure }
      try append(.saving)
      try shutters?.synchronize()
      try shutters?.close()
      try binary.synchronize()
      try log.synchronize()
      try binary.close()
      try log.close()
    }
  }

  // These events happen after inventory publication. The local continuation
  // must never invalidate manifest sizes or alter a resumable archive.
  private static let tailLock = NSLock()
  static func note(_ event: SessionEvent, in directory: URL) {
    tailLock.withLock {
      let url = directory.appendingPathComponent("lifecycle.jsonl")
      guard FileManager.default.fileExists(atPath: directory.appendingPathComponent("session.jsonl").path)
      else { return }
      do {
        if !FileManager.default.fileExists(atPath: url.path) {
          try Data().write(to: url, options: .withoutOverwriting)
        }
        let file = try FileHandle(forWritingTo: url)
        defer { try? file.close() }
        let line = try SessionRecord.line(event)
        if try file.seekToEnd() + UInt64(line.count) <= 1 << 20 { try file.write(contentsOf: line) }
      } catch { NSLog("Could not append scan lifecycle") }
    }
  }
}

/// Active directories are excluded while a foreground resume enumerates
/// Captures. A process restart naturally releases all reservations.
final class RecordingDirectories: @unchecked Sendable {
  static let shared = RecordingDirectories()
  private let lock = NSLock()
  private var paths = Set<String>()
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
        // ScanMesh accepts a 512-byte header, 2M vertices and 4M faces.
        let maxPLY = 512 + 2_000_000 * 12 + 4_000_000 * 14
        guard (1...maxPLY).contains(span.bytes),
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
