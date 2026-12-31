import Capture
import Foundation

protocol MovieSamples: Sendable {
  /// Presentation times on the movie timeline, in seconds. Decode order can differ.
  func times(in movie: URL) async throws -> [Double]
}

struct VideoRecovery: Sendable {
  enum Failure: String, Error {
    case missingFrameZero = "No matching recorded frame at time zero"
    case invalidTimes = "Invalid movie presentation times"
    case unreadableMovie = "No readable video samples"
    case oversizedMovie = "Movie exceeds the bundle file limit"
    case invalidLog = "Invalid frame log"
  }

  let directory: URL
  private var fm: FileManager { .default }
  private let decoder = JSONDecoder()
  private var log: URL { directory.appendingPathComponent("frames.jsonl") }
  private var movie: URL { directory.appendingPathComponent("rgb.mov") }
  private var manifest: URL { directory.appendingPathComponent("manifest.json") }
  var evidence: URL {
    directory.deletingLastPathComponent().deletingLastPathComponent()
      .appendingPathComponent("ScanRecovery/" + directory.lastPathComponent)
  }
  var original: URL { evidence.appendingPathComponent("frames.jsonl") }

  /// Deleting a scan deletes its evidence too, also what a repair in quarantine left.
  func removeEvidence() throws {
    let base = directory.deletingLastPathComponent().deletingLastPathComponent()
    for shelf in ["ScanRecovery/", "Quarantine/ScanRecovery/"] {
      let copy = base.appendingPathComponent(shelf + directory.lastPathComponent)
      if try Self.attributes(copy) != nil { try fm.removeItem(at: copy) }
    }
  }

  /// Never treat a protected file as a missing or malformed optional member.
  static func attributes(_ url: URL) throws -> [FileAttributeKey: Any]? {
    do { return try FileManager.default.attributesOfItem(atPath: url.path) }
    catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
      return nil
    }
  }

  private func size(_ url: URL) throws -> Int? {
    guard let info = try Self.attributes(url), info[.type] as? FileAttributeType == .typeRegular else { return nil }
    return (info[.size] as? NSNumber)?.intValue
  }

  private func optional(_ name: String, limit: Int) throws -> Data? {
    let url = directory.appendingPathComponent(name)
    guard let count = try size(url), count > 0, count <= limit else { return nil }
    return try Data(contentsOf: url)
  }

  func candidate() throws -> Bool {
    guard directory.deletingLastPathComponent().lastPathComponent == "Captures",
      try Self.attributes(manifest) == nil, try size(log) != nil, try size(movie) ?? 0 > 0 else { return false }
    for name in ["stills.json", "area.json", "shutters.bin", "still_00000000.jpg", StoredScan.file] {
      if try Self.attributes(directory.appendingPathComponent(name)) != nil { return false }
    }
    return try !isModelSession()
  }

  private func startEvent() throws -> SessionEvent? {
    let url = directory.appendingPathComponent("session.jsonl")
    guard try size(url) != nil else { return nil }
    let input = try FileHandle(forReadingFrom: url)
    defer { try? input.close() }
    guard let data = try input.read(upToCount: 16384), let end = data.firstIndex(of: 10) else { return nil }
    return try? decoder.decode(SessionRecord.self, from: data[..<end]).event
  }

  func isModelSession() throws -> Bool {
    if case .start(_, let model, let video, _) = try startEvent() { return model || !video }
    return false
  }

  /// Places needs only the last complete timestamp while the full pass is running.
  func lastTimestamp() -> Double? {
    do {
      let file = try FileHandle(forReadingFrom: log)
      defer { try? file.close() }
      let length = try file.seekToEnd()
      let count = min(length, 32768)
      try file.seek(toOffset: length - count)
      guard let data = try file.read(upToCount: Int(count)), let end = data.lastIndex(of: 10) else { return nil }
      for line in data[..<end].split(separator: 10).reversed() {
        if let frame = try? decoder.decode(CaptureFrame.self, from: line) { return frame.timestamp }
      }
    } catch {}
    return nil
  }

  /// The committed prefix ends at the first torn or invalid record. A later newline
  /// cannot turn the tail into trustworthy observations.
  private func prefix(_ data: Data) -> ([CaptureFrame], Int) {
    var frames: [CaptureFrame] = []
    var lines = 0
    var start = data.startIndex
    while start < data.endIndex {
      lines += 1
      guard let end = data[start...].firstIndex(of: 10) else { break }
      if frames.count == lines - 1, end - start < 16384,
        let frame = try? decoder.decode(CaptureFrame.self, from: data[start..<end]),
        frame.index == frames.count, frame.timestamp > (frames.last?.timestamp ?? -1),
        frame.imageWidth > 0, frame.imageHeight > 0,
        frames.first.map({ $0.imageWidth == frame.imageWidth && $0.imageHeight == frame.imageHeight }) ?? true,
        Self.validCamera(frame) {
        frames.append(frame)
      }
      start = end + 1
    }
    return (frames, lines)
  }

  /// Same pinhole and rigid-pose checks as capture_bundle.validate_frame.
  private static func validCamera(_ frame: CaptureFrame) -> Bool {
    let k = frame.intrinsics, t = frame.transform
    guard frame.exposureIsValid, k.count == 9, t.count == 16, k[0] > 0, k[4] > 0,
      k[1] == 0, k[3] == 0, k[6] == 0, k[7] == 0, k[8] == 1 else { return false }
    guard frame.trackingState == "normal" else { return true }
    for i in 0..<3 {
      guard abs(t[12 + i]) <= 1e-6 else { return false }
      for j in i..<3 {
        var dot = 0.0
        for r in [0, 4, 8] { dot += t[r + i] * t[r + j] }
        guard abs(dot - (i == j ? 1 : 0)) <= 1e-3 else { return false }
      }
    }
    let determinant = t[0] * (t[5]*t[10] - t[6]*t[9]) - t[1] * (t[4]*t[10] - t[6]*t[8])
      + t[2] * (t[4]*t[9] - t[5]*t[8])
    return abs(t[15] - 1) <= 1e-6 && determinant > 0
  }

  private func match(_ rows: [CaptureFrame], times: [Double]) throws -> ([CaptureFrame], Int) {
    let tolerance = 0.001
    guard times.count <= 1_000_000, times.allSatisfy(\.isFinite) else { throw Failure.invalidTimes }
    let sorted = times.sorted()
    // Never rebase the first surviving sample: that can shift every pose by a frame.
    guard let first = rows.first, first.timestamp == 0, abs(sorted[0]) <= tolerance else {
      throw Failure.missingFrameZero
    }
    var output: [CaptureFrame] = []
    var next = 0, missing = 0
    for (index, time) in sorted.enumerated() {
      if index > 0, time - sorted[index - 1] <= 2 * tolerance { throw Failure.invalidTimes }
      while next < rows.count && rows[next].timestamp < time - tolerance { next += 1 }
      if next < rows.count, abs(rows[next].timestamp - time) <= tolerance {
        var row = rows[next]
        row.index = index
        output.append(row)
        next += 1
      } else {
        // ffmpeg selects by decoded frame number. Keep the slot but give reconstruction
        // neither tracking nor depth, so later samples still use their own poses.
        output.append(CaptureFrame(index: index, timestamp: time, transform: first.transform,
          intrinsics: first.intrinsics, imageWidth: first.imageWidth, imageHeight: first.imageHeight,
          trackingState: "notAvailable"))
        missing += 1
      }
    }
    return (output, missing)
  }

  private func depth(_ ref: DepthReference?, files: inout [String: Int]) throws -> DepthReference? {
    guard let ref, (1...4096).contains(ref.width), (1...4096).contains(ref.height),
      ref.file != ref.confidence, files[ref.file] == nil, files[ref.confidence] == nil,
      CaptureBundleWriter.safeName(ref.file), CaptureBundleWriter.safeName(ref.confidence),
      [".f16", ".f32", ".f32z"].contains(where: ref.file.hasSuffix),
      [".u8", ".u8z"].contains(where: ref.confidence.hasSuffix),
      let depth = try optional(ref.file, limit: DepthCodec.depth.limit(width: ref.width, height: ref.height)),
      let mask = try optional(ref.confidence, limit: DepthCodec.confidence.limit(width: ref.width, height: ref.height)),
      (try? DepthCodec.metres(depth, width: ref.width, height: ref.height, name: ref.file)) != nil,
      (try? DepthCodec.mask(mask, width: ref.width, height: ref.height, name: ref.confidence)) != nil
    else { return nil }
    files[ref.file] = depth.count
    files[ref.confidence] = mask.count
    return ref
  }

  private func location(files: inout [String: Int]) throws -> CaptureLocation? {
    guard let data = try optional("location.jsonl", limit: 64 << 20), data.last == 10 else { return nil }
    var best: CaptureLocation?
    for line in data.dropLast().split(separator: 10, omittingEmptySubsequences: false) {
      guard line.count < 16384, let fix = try? decoder.decode(CaptureLocation.self, from: Data(line)),
        fix.isValid, let object = try? JSONSerialization.jsonObject(with: Data(line)) as? [String: Any],
        object.count == 6 else { return nil }
      if fix.improves(best) { best = fix }
    }
    files["location.jsonl"] = data.count
    return best
  }

  private func session(files: inout [String: Int]) throws -> (String, Date) {
    let binary = try size(directory.appendingPathComponent("session.bin"))
    let log = try size(directory.appendingPathComponent("session.jsonl"))
    var start: (String, Date)?
    if case .start(let device, _, _, let date) = try startEvent() { start = (device, date) }
    var valid = false
    if let log, let binary, binary <= SessionJournal.meshLimit + SessionJournal.surfaceLimit,
      start != nil, !SessionJournal.replayOmitted(in: directory) {
      do {
        valid = true
        try SessionJournal.read(in: directory) { record in
          switch record.event {
          case .mesh(_, _, let span):
            if span.offset + span.bytes > binary { valid = false }
          case .request(_, _, _, let span?):
            if span.offset < 0 || span.bytes < 0 || span.offset > binary - span.bytes { valid = false }
          case .sensor: valid = false  // Needs shutters.bin, which a video never includes.
          default: break
          }
        }
      } catch is DecodingError { valid = false }
      catch is CaptureError { valid = false }
      if valid {
        files["session.jsonl"] = log
        files["session.bin"] = binary
      }
    }
    if !valid && !SessionJournal.replayOmitted(in: directory) {
      SessionJournal.note(.error(stage: "replayOmitted", code: "incomplete"), in: directory)
    }
    if let start { return start }
    let info = try fm.attributesOfItem(atPath: directory.path)
    guard let date = (info[.creationDate] ?? info[.modificationDate]) as? Date else { throw CaptureError.incomplete }
    return ("Unknown", date)
  }

  private func cause() throws -> (String, String)? {
    guard let data = try optional("lifecycle.jsonl", limit: 1 << 20) else { return nil }
    for line in data.split(separator: 10) {
      if let record = try? decoder.decode(SessionRecord.self, from: line),
        case .error(let stage, let code) = record.event, stage == "write" || stage == "finish" {
        return (stage, code)
      }
    }
    return nil
  }

  /// The original stays outside the archive. A retry after replacing the log must
  /// compute the same alignment and drop counts from that original.
  @discardableResult
  func repair(using reader: any MovieSamples, afterLog: () throws -> Void = {}) async throws -> Bool {
    guard try candidate() else { return false }
    try SessionJournal.preserveLifecycle(in: directory, evidence: evidence)
    var files: [String: Int] = [:]
    let source = try Self.attributes(original) == nil ? log : original
    guard let bytes = try size(source), bytes > 0, bytes <= 64 << 20 else { throw Failure.invalidLog }
    let data = try Data(contentsOf: source)
    let (rows, lines) = prefix(data)
    guard rows.first?.timestamp == 0 else { throw Failure.missingFrameZero }
    guard let length = try size(movie), length > 0 else { throw CaptureError.invalidFile }
    guard length < 8_589_934_592 else { throw Failure.oversizedMovie }
    // A lock during the read can look like a missing track or an empty movie.
    try FileHandle(forReadingFrom: movie).close()
    let times: [Double]
    do {
      times = try await reader.times(in: movie)
      guard !times.isEmpty else { throw Failure.unreadableMovie }
    } catch {
      try FileHandle(forReadingFrom: movie).close()
      throw error
    }
    var (frames, missing) = try match(rows, times: times)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    var rebuilt = Data()
    func appendFrame(_ i: Int) throws {
      frames[i].depth = try depth(frames[i].depth, files: &files)
      frames[i].smoothedDepth = try depth(frames[i].smoothedDepth, files: &files)
      let line = try encoder.encode(frames[i])
      guard line.count < 16384 else { throw Failure.invalidLog }
      rebuilt.append(line)
      rebuilt.append(10)
    }
    for i in frames.indices {
      #if canImport(ObjectiveC)
        // Release each depth packet's Foundation buffers before reading the next.
        try autoreleasepool { try appendFrame(i) }
      #else
        try appendFrame(i)
      #endif
    }
    let (device, start) = try session(files: &files)
    let fix = try location(files: &files)
    if let info = try optional("capture-info.json", limit: 64 << 10), CaptureDetails.read(info) != nil {
      files["capture-info.json"] = info.count
    }
    guard try size(movie) == length else { throw CaptureError.incomplete }
    files["rgb.mov"] = length
    files["frames.jsonl"] = rebuilt.count
    let error = try cause()
    let report = CaptureManifest.Recovery(stage: error?.0, code: error?.1,
      rowsDropped: lines - frames.count + missing, samplesWithoutRows: missing, duration: frames.last!.timestamp)
    let inventory = files.map { BundleFile(path: $0.key, bytes: UInt64($0.value)) }.sorted { $0.path < $1.path }
    let metadata = try encoder.encode(CaptureManifest(device: device, startedAt: start, frames: frames,
      files: inventory, location: fix, recovered: report))
    guard metadata.count <= 64 << 20 else { throw Failure.invalidLog }
    try fm.createDirectory(at: evidence, withIntermediateDirectories: true)
    if source == log {
      try data.write(to: original, options: .atomic)
    } else {
      let current = try Data(contentsOf: log, options: .mappedIfSafe)
      if current != data && current != rebuilt {
        let copy = evidence.appendingPathComponent("frames-" + UUID().uuidString + ".jsonl")
        try current.write(to: copy, options: .atomic)
      }
    }
    try rebuilt.write(to: log, options: .atomic)
    try afterLog()
    try retireArchive()
    try metadata.write(to: manifest, options: .atomic)
    SessionJournal.note(.saved, in: directory)
    return true
  }
}
