import Capture
import Foundation

struct LensMetadata: Codable, Sendable {
  var focalLength: Double?
  var equivalent35: Double?
  var lens: String?
  var make: String?
  var model: String?
  var orientation: Int?
}

struct ModelSamples: Sendable {
  struct Depth: Sendable {
    let width, height: Int
    let values: SessionSpan
    let confidence: SessionSpan?

    func metres(in directory: URL, frame: CaptureFrame) throws -> [Float]? {
      guard (1...4096).contains(width), (1...4096).contains(height),
        (1...16384).contains(frame.imageWidth), (1...16384).contains(frame.imageHeight),
        frame.imageWidth * height == frame.imageHeight * width,
        values.bytes == width * height * 2, values.offset >= 0
      else { return nil }
      let handle = try FileHandle(forReadingFrom: directory.appendingPathComponent("shutters.bin"))
      defer { try? handle.close() }
      func read(_ span: SessionSpan) throws -> Data {
        guard span.offset >= 0, UInt64(span.offset) + UInt64(span.bytes) <= (try handle.seekToEnd())
        else { throw CaptureError.incomplete }
        try handle.seek(toOffset: UInt64(span.offset))
        guard let data = try handle.read(upToCount: span.bytes), data.count == span.bytes
        else { throw CaptureError.incomplete }
        return data
      }
      let data = try read(values)
      if let confidence, confidence.offset < 0 || confidence.bytes != width * height { return nil }
      let mask = try confidence.map(read)
      return data.withUnsafeBytes { bytes in
        (0..<(width * height)).map { index in
          let bits = bytes.loadUnaligned(fromByteOffset: 2 * index, as: UInt16.self)
          let value = Float(Float16(bitPattern: UInt16(littleEndian: bits)))
          return value.isFinite && value > 0 && mask?[index] != 0 ? value : .nan
        }
      }
    }
  }

  let directory: URL
  let stills: [CaptureStill]
  var depth: [Int: Depth] = [:]
  var adjacent: [Int: CaptureFrame] = [:]
  var lenses: [Int: LensMetadata] = [:]

  static func readStills(_ directory: URL) throws -> [CaptureStill] {
    let stills = try JSONDecoder().decode([CaptureStill].self,
      from: ScanMetadata.read(directory.appendingPathComponent("stills.json")))
    guard !stills.isEmpty else { throw CaptureError.incomplete }
    for (i, still) in stills.enumerated() {
      let frame = still.frame
      guard still.file == String(format: "still_%08d.jpg", i), frame.index == i,
        frame.transform.count == 16, frame.intrinsics.count == 9,
        frame.transform.allSatisfy({ Float($0).isFinite }), frame.intrinsics.allSatisfy({ Float($0).isFinite }),
        (1...16384).contains(frame.imageWidth), (1...16384).contains(frame.imageHeight)
      else { throw CaptureError.invalidFrame }
    }
    return stills
  }

  init(_ directory: URL) throws {
    self.directory = directory
    let decoder = JSONDecoder()
    stills = try Self.readStills(directory)
    // Stream the ordered timeline once, retaining only the closest frame per still.
    if let timeline = try? ScanMetadata.read(directory.appendingPathComponent("frames.jsonl")) {
      var start = 0
      var cursor = timeline.startIndex
      while cursor < timeline.endIndex {
        let end = timeline[cursor...].firstIndex(of: 10) ?? timeline.endIndex
        let line = timeline[cursor..<end]
        cursor = end + 1
        guard let preview = try? decoder.decode(CaptureFrame.self, from: line),
          preview.depth != nil, preview.trackingState == "normal"
        else { continue }
        while start < stills.count && stills[start].frame.timestamp < preview.timestamp - 0.2 {
          start += 1
        }
        for i in start..<stills.count {
          let time = stills[i].frame.timestamp
          if time > preview.timestamp + 0.2 { break }
          if abs(preview.timestamp - time) < abs((adjacent[i]?.timestamp ?? .infinity) - time) {
            adjacent[i] = preview
          }
        }
      }
    }
    guard FileManager.default.fileExists(atPath: directory.appendingPathComponent("session.jsonl").path),
      !SessionJournal.replayOmitted(in: directory)
    else { return }
    // Match the exact shutter timestamp to its decision, never the nearest preview.
    var pending: (Double, Depth)?
    try SessionJournal.read(in: directory) { record in
      switch record.event {
      case .sensor(let time, let jpeg, let w, let h, let span, let mask):
        pending =
          jpeg == nil
          ? span.map { (time, Depth(width: w, height: h, values: $0, confidence: mask)) } : nil
      case .calibration(let index, let exif): lenses[index] = exif
      case .result(let result):
        if let (time, map) = pending, let frame = result.frame, result.outcome == .accepted,
          frame.timestamp == time, stills.indices.contains(frame.index),
          frame.transform == stills[frame.index].frame.transform
        {
          depth[frame.index] = map
        }
        pending = nil
      default: break
      }
    }
  }

  static func gravity(_ frame: CaptureFrame) -> SIMD3<Double> {
    // R transpose times world down, in native sensor camera axes.
    let t = frame.transform
    return [-t[4], -t[5], -t[6]]
  }

  func indices(limit: Int) -> [Int] {
    guard limit > 0, !stills.isEmpty else { return [] }
    if stills.count <= limit { return Array(stills.indices) }
    if limit == 1 { return [0] }
    return (0..<limit).map { $0 * (stills.count - 1) / (limit - 1) }
  }
}

extension ModelSamples {
  struct Map: Sendable {
    let width, height: Int
    let values: [Float]
  }

  /// A shutter may lack sceneDepth. Only borrow tracked, calibrated raw samples within
  /// one frame of the 5 Hz depth stream. Unobserved pixels and low confidence stay holes.
  func depthMap(at index: Int) -> Map? {
    guard stills.indices.contains(index) else { return nil }
    let frame = stills[index].frame
    if let raw = depth[index], let values = try? raw.metres(in: directory, frame: frame),
      values.contains(where: \.isFinite)
    {
      return Map(width: raw.width, height: raw.height, values: values)
    }
    guard let preview = adjacent[index], let ref = preview.depth,
      CaptureBundleWriter.safeName(ref.file), CaptureBundleWriter.safeName(ref.confidence),
      (1...4096).contains(ref.width), (1...4096).contains(ref.height),
      let data = try? ScanMetadata.read(directory.appendingPathComponent(ref.file),
        limit: ref.width * ref.height * 2),
      let mask = try? ScanMetadata.read(directory.appendingPathComponent(ref.confidence),
        limit: ref.width * ref.height),
      mask.count == ref.width * ref.height, data.count == mask.count * 2
    else { return nil }
    let values = data.withUnsafeBytes { bytes in
      mask.indices.map { i -> Float in
        guard mask[i] > 0 else { return .nan }
        return Float(
          Float16(
            bitPattern: UInt16(
              littleEndian:
                bytes.loadUnaligned(fromByteOffset: i * 2, as: UInt16.self))))
      }
    }
    return Self.project(
      Map(width: ref.width, height: ref.height, values: values),
      from: preview, to: frame)
  }

  static func project(_ map: Map, from source: CaptureFrame, to still: CaptureFrame) -> Map? {
    guard (1...4096).contains(map.width), (1...4096).contains(map.height),
      (1...16384).contains(still.imageWidth), (1...16384).contains(still.imageHeight),
      source.trackingState == "normal", abs(source.timestamp - still.timestamp) <= 0.2,
      let a = MeshPose(frame: source), let b = MeshPose(frame: still),
      (1...16384).contains(source.imageWidth), (1...16384).contains(source.imageHeight),
      source.imageWidth * map.height == source.imageHeight * map.width,
      source.intrinsics.count == 9, still.intrinsics.count == 9,
      map.values.count == map.width * map.height, still.imageWidth > 0
    else { return nil }
    let k = source.intrinsics.map(Float.init)
    let target = still.intrinsics.map(Float.init)
    guard k[0] > 0, k[4] > 0, target[0] > 0, target[4] > 0 else { return nil }
    let height = map.width * still.imageHeight / still.imageWidth
    guard (1...4096).contains(height), height * still.imageWidth == still.imageHeight * map.width
    else { return nil }
    let inputScale = Float(source.imageWidth) / Float(map.width)
    let outputScale = Float(map.width) / Float(still.imageWidth)
    var result = [Float](repeating: .nan, count: height * map.width)
    for (i, z) in map.values.enumerated() where z.isFinite && z > 0 {
      let u = (Float(i % map.width) + 0.5) * inputScale - 0.5
      let v = (Float(i / map.width) + 0.5) * inputScale - 0.5
      let q = SIMD3((u - k[2]) / k[0], (k[5] - v) / k[4], -1) * z
      let p = b.local(a.position(q))
      guard p.z < 0, p.z.isFinite else { continue }
      let x = (target[2] - target[0] * p.x / p.z + 0.5) * outputScale
      let y = (target[5] + target[4] * p.y / p.z + 0.5) * outputScale
      guard x >= 0, x < Float(map.width), y >= 0, y < Float(height) else { continue }
      let slot = Int(y) * map.width + Int(x)
      if !result[slot].isFinite || -p.z < result[slot] { result[slot] = -p.z }
    }
    return result.contains(where: \.isFinite)
      ? Map(width: map.width, height: height, values: result) : nil
  }
}

/// The capture is immutable. Publish one complete file at a time, outside the
/// input directory until finalized. A pause or retry reuses committed images.
extension ModelSamples {
  func writeFolder(indices: [Int], encode: (Int, URL) throws -> Void) throws -> URL {
    guard !indices.isEmpty else { throw CaptureError.incomplete }
    let fm = FileManager.default
    let root = ScanSidecars(capture: directory).directory
      .appendingPathComponent("heic-v1-\(stills.count)-\(indices.count)")
    let folder = root.appendingPathComponent("images")
    for dir in [root, folder] {
      try fm.createDirectory(at: dir, withIntermediateDirectories: true)
      let info = try dir.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
      guard info.isDirectory == true, info.isSymbolicLink != true else { throw CaptureError.invalidFile }
    }
    let pending = root.appendingPathComponent("encoding.heic")
    if fm.fileExists(atPath: pending.path) { try fm.removeItem(at: pending) }
    defer { try? fm.removeItem(at: pending) }
    for index in indices {
      try Task.checkCancellation()
      guard stills.indices.contains(index) else { throw CaptureError.invalidFrame }
      let target = folder.appendingPathComponent(String(format: "%08d.heic", index))
      let cached = fm.fileExists(atPath: target.path)
      if !cached { try encode(index, pending) }
      let info = try (cached ? target : pending).resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
      guard info.isRegularFile == true, info.isSymbolicLink != true, (info.fileSize ?? 0) > 0
      else { throw CaptureError.invalidFile }
      if !cached { try fm.moveItem(at: pending, to: target) }
    }
    guard try fm.contentsOfDirectory(atPath: folder.path).count == indices.count
    else { throw CaptureError.invalidFile }
    return folder
  }
}
