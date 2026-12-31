import DroneKit
import Foundation

/// Do not match by filename, filesystem date, arrival time or file picker order.
/// mediaTime is camera presentation time, synchronised with the recording by its adapter.
struct FlightSample: Codable, Sendable {
  let leg: Int
  let time: Double
  let camera: Pose
  let body: Pose
  var signature: UInt64? = nil
}

/// The file reader must supply independent common frame IDs, including both ends.
/// A matching nominal frame rate or the time the Record button was pressed is insufficient.
struct RecordingIndex: Codable, Sendable {
  let file: String
  let bytes: Int64
  let sha256: String
  let leg: Int
  let ptsUs: [Int]
  let anchors: [[Int]]
}

struct RecordingProof: Encodable, Sendable {
  let sha256: String
  let leg: Int
  let ptsUs, logUs: [Int]
  let anchors: [[Int]]

  func align() throws -> Alignment {
    let bad = DroneImportError.invalidMedia
    for times in [ptsUs, logUs] {
      guard (3...250_000).contains(times.count), times.first! >= 0, times.last! < (1 << 53),
        zip(times, times.dropFirst()).allSatisfy({ $0 < $1 })
      else { throw bad }
    }
    guard (3...4096).contains(anchors.count), anchors.first?.first == 0,
      anchors.last?.first == ptsUs.count - 1,
      (0...255).contains(leg), sha256.utf8.count == 64,
      sha256.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) })
    else { throw bad }
    func median(_ values: [Int]) -> Double {
      let list = values.sorted()
      return Double(list[list.count / 2] + list[(list.count - 1) / 2]) / 2
    }
    let gaps = zip(ptsUs.dropFirst(), ptsUs).map(-)
    let period = median(gaps)
    guard (1_000_000.0 / 240...200_000).contains(period) else { throw bad }
    var fixed = [Int: Int]()
    var offsets = [Int]()
    var prior = [-1, -1]
    for pair in anchors {
      guard pair.count == 2, ptsUs.indices.contains(pair[0]), logUs.indices.contains(pair[1]),
        pair[0] > prior[0], pair[1] > prior[1]
      else { throw bad }
      fixed[pair[0]] = pair[1]
      offsets.append(logUs[pair[1]] - ptsUs[pair[0]])
      prior = pair
    }
    guard Double(offsets.max()! - offsets.min()!) <= period else {
      throw DroneImportError.unmatched
    }
    let offset = Int(median(offsets).rounded(.toNearestOrEven))
    var indices = [Int]()
    var cursor = 0
    var worst = 0
    for (i, time) in ptsUs.enumerated() {
      let target = time + offset
      while cursor < logUs.count && logUs[cursor] < target { cursor += 1 }
      var j = cursor
      if let index = fixed[i] {
        j = index
      } else if j == logUs.count {
        j -= 1
      } else if j > 0 {
        let left = target - logUs[j - 1]
        let right = logUs[j] - target
        guard left != right else { throw DroneImportError.ambiguous }
        if left < right { j -= 1 }
      }
      let error = abs(logUs[j] - target)
      guard j > (indices.last ?? -1), Double(error) <= period,
        error <= min(gaps[max(0, i - 1)], gaps[min(i, gaps.count - 1)])
      else { throw DroneImportError.unmatched }
      indices.append(j)
      worst = max(worst, error)
    }
    return Alignment(sha256: sha256, offsetUs: offset, worstUs: worst, logIndices: indices)
  }
}

struct Alignment: Codable, Equatable, Sendable {
  let sha256: String
  let offsetUs, worstUs: Int
  let logIndices: [Int]
}
struct FrameMatch: Codable, Sendable {
  let sample: FlightSample
  let file: String
  let frame: Int
}
enum DroneImportError: Error {
  case invalidLog, invalidMedia, ambiguous, unmatched, notLocal, metered
}

struct DroneImport {
  static func align(log: [FlightSample], media: [RecordingIndex]) throws -> (
    proofs: [RecordingProof], matches: [FrameMatch]
  ) {
    guard (1...250_000).contains(log.count), (1...64).contains(media.count),
      Set(media.map(\.sha256)).count == media.count
    else { throw DroneImportError.invalidMedia }
    var lastTime = -Double.infinity
    var lastLeg = -1
    for row in log {
      guard row.time > lastTime, (0...9e9).contains(row.time), row.leg >= lastLeg,
        row.camera.sound, row.body.sound
      else { throw DroneImportError.invalidLog }
      lastTime = row.time
      lastLeg = row.leg
    }
    let groups = Dictionary(grouping: log, by: \.leg)
    guard Set(groups.keys) == Set(media.map(\.leg)) else { throw DroneImportError.unmatched }
    var names = Set<String>()
    var total = 0
    var aligned = [(RecordingProof, [FrameMatch])]()
    for clip in media {
      let path = clip.file.lowercased()
      guard clip.bytes > 0, path.utf8.count <= 128, !path.hasPrefix("."),
        path.utf8.allSatisfy({
          (97...122).contains($0) || (48...57).contains($0) || [45, 46, 95].contains($0)
        }),
        path.hasSuffix(".mp4") || path.hasSuffix(".mov"), names.insert(path).inserted,
        let rows = groups[clip.leg]
      else { throw DroneImportError.invalidMedia }
      total += rows.count + clip.ptsUs.count
      guard total <= 500_000 else { throw DroneImportError.invalidLog }
      let proof = RecordingProof(
        sha256: clip.sha256, leg: clip.leg, ptsUs: clip.ptsUs,
        logUs: rows.map { Int(($0.time * 1e6).rounded()) }, anchors: clip.anchors)
      let indices = try proof.align().logIndices
      let matches = indices.enumerated().map {
        FrameMatch(sample: rows[$1], file: clip.file, frame: $0)
      }
      aligned.append((proof, matches))
    }
    aligned.sort { $0.1[0].sample.time < $1.1[0].sample.time }
    let matches = aligned.flatMap { $0.1 }
    guard zip(matches, matches.dropFirst()).allSatisfy({ $0.sample.time < $1.sample.time })
    else { throw DroneImportError.ambiguous }
    return (aligned.map { $0.0 }, matches)
  }

  /// Stage outside Captures so an ordinary launch sweep cannot pick up unmetered-only files.
  /// A cancelled copy never leaves a partially published directory.
  static func stage(
    scanID: UUID, log: [FlightSample], media: [RecordingIndex], urls: [URL],
    root: URL, progress: @Sendable (Double) -> Void
  ) throws -> URL {
    let matches = try align(log: log, media: media).matches
    let fm = FileManager.default
    let temp = root.appendingPathComponent(UUID().uuidString)
    let destination = root.appendingPathComponent(scanID.uuidString)
    guard urls.count == media.count, root.isFileURL else { throw DroneImportError.invalidMedia }
    try fm.createDirectory(at: temp, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: temp) }
    let total = media.reduce(0.0) { $0 + Double($1.bytes) }
    var completed = 0.0
    for clip in media {
      guard let url = urls.first(where: { $0.lastPathComponent == clip.file }), url.isFileURL,
        try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]).isRegularFile
          == true,
        try url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true
      else { throw DroneImportError.notLocal }
      let target = temp.appendingPathComponent(clip.file)
      guard fm.createFile(atPath: target.path, contents: nil) else {
        throw DroneImportError.invalidMedia
      }
      let source = try FileHandle(forReadingFrom: url)
      defer { try? source.close() }
      let output = try FileHandle(forWritingTo: target)
      defer { try? output.close() }
      var left = clip.bytes
      while let data = try source.read(upToCount: 1 << 20), !data.isEmpty {
        try Task.checkCancellation()
        left -= Int64(data.count)
        guard left >= 0 else { throw DroneImportError.invalidMedia }
        try output.write(contentsOf: data)
        completed += Double(data.count)
        progress(completed / total)
      }
      guard left == 0 else { throw DroneImportError.invalidMedia }
      try output.synchronize()
    }
    let encoder = JSONEncoder()
    try encoder.encode(matches).write(to: temp.appendingPathComponent("matches.json"))
    try encoder.encode(media).write(to: temp.appendingPathComponent("clips.json"))
    try Task.checkCancellation()
    try fm.moveItem(at: temp, to: destination)
    return destination
  }
}

/// Horizontal brightness comparisons in a common unrotated 9×8 grid. Only exact,
/// unique correspondences can vote. Reject flat or repeated views instead of using
/// a tunable similarity threshold. The clock fit independently checks all frames.
enum FrameIdentity {
  static func signature(_ frame: CameraFrame) -> UInt64? {
    guard frame.usable else { return nil }
    return signature(width: frame.width, height: frame.height) { x, y in
      frame.luma[y * frame.width + x]
    }
  }
  static func signature(width: Int, height: Int, read: (Int, Int) -> UInt8) -> UInt64? {
    guard width >= 36, height >= 32, width <= 8192, height <= 8192 else { return nil }
    var bits = UInt64(0)
    for row in 0..<8 {
      var last = 0
      for col in 0..<9 {
        var sum = 0
        for y in 0..<4 {
          for x in 0..<4 {
            sum += Int(
              read((col * 8 + x * 2 + 1) * width / 72, (row * 8 + y * 2 + 1) * height / 64))
          }
        }
        if col > 0 { bits = (bits << 1) | (last > sum ? 1 : 0) }
        last = sum
      }
    }
    return bits == 0 || bits == .max ? nil : bits
  }

  static func recording(
    file: String, bytes: Int64, sha256: String, pts: [Int], pictures: [UInt64?],
    log: [FlightSample]
  ) throws -> RecordingIndex {
    guard (3...250_000).contains(pts.count), pictures.count == pts.count, log.count <= 250_000
    else {
      throw DroneImportError.invalidMedia
    }
    func unique(_ values: [UInt64?]) -> [UInt64: Int] {
      var map = [UInt64: Int]()
      for (i, value) in values.enumerated() {
        if let value { map[value] = map[value] == nil ? i : -1 }
      }
      return map
    }
    let video = unique(pictures)
    let rows = unique(log.map(\.signature))
    var hits = [(Int, Int)]()
    for (i, picture) in pictures.enumerated() {
      guard let picture, video[picture] == i, let j = rows[picture], j >= 0 else { continue }
      hits.append((i, j))
    }
    guard let first = hits.first, let last = hits.last, first.0 == 0, last.0 == pts.count - 1 else {
      throw DroneImportError.unmatched
    }
    let leg = log[first.1].leg
    let start = log.firstIndex(where: { $0.leg == leg }) ?? 0
    guard hits.allSatisfy({ log[$0.1].leg == leg }),
      zip(hits, hits.dropFirst()).allSatisfy({ $0.1 < $1.1 })
    else { throw DroneImportError.ambiguous }
    let n = min(4096, hits.count)
    let anchors = (0..<n).map { index -> [Int] in
      let pair = hits[index * (hits.count - 1) / (n - 1)]
      return [pair.0, pair.1 - start]
    }
    guard n >= 3 else { throw DroneImportError.unmatched }
    return RecordingIndex(
      file: file, bytes: bytes, sha256: sha256, leg: leg, ptsUs: pts, anchors: anchors)
  }
}
