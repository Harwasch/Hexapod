import Foundation

public enum CaptureError: Error {
  case invalidFrame, invalidFile, closed, incomplete, unsupported, recordingFailed
}

public struct DepthReference: Codable, Equatable, Sendable {
  public var file: String
  public var confidence: String
  public var width: Int
  public var height: Int

  public init(file: String, confidence: String, width: Int, height: Int) {
    self.file = file
    self.confidence = confidence
    self.width = width
    self.height = height
  }
}

public struct CaptureFrame: Codable, Equatable, Sendable {
  public var index: Int
  /// Seconds since the first recorded ARFrame; also the HEVC presentation timestamp.
  public var timestamp: Double
  /// Row-major, camera-to-world, metres, ARKit axes.
  public var transform: [Double]
  /// Row-major, in unrotated capturedImage pixel coordinates.
  public var intrinsics: [Double]
  public var imageWidth: Int
  public var imageHeight: Int
  public var trackingState: String
  public var depth: DepthReference?
  public var smoothedDepth: DepthReference?
  /// The frame's shutter time (ARCamera.exposureDuration), seconds.
  public var exposureDurationS: Double?
  /// ARCamera.exposureOffset: the camera's bias from its own metered exposure, EV.
  public var exposureOffsetEV: Double?
  /// The primary camera's ISO when the frame was admitted.
  public var iso: Double?
  /// The primary camera's device white-balance gains, red/green/blue.
  public var whiteBalanceGains: [Double]?

  public init(
    index: Int, timestamp: Double, transform: [Double], intrinsics: [Double],
    imageWidth: Int, imageHeight: Int, trackingState: String,
    depth: DepthReference? = nil, smoothedDepth: DepthReference? = nil,
    exposure: CaptureExposure? = nil
  ) {
    self.index = index
    self.timestamp = timestamp
    self.transform = transform
    self.intrinsics = intrinsics
    self.imageWidth = imageWidth
    self.imageHeight = imageHeight
    self.trackingState = trackingState
    self.depth = depth
    self.smoothedDepth = smoothedDepth
    exposureDurationS = exposure?.durationS
    exposureOffsetEV = exposure?.offsetEV
    iso = exposure?.iso
    whiteBalanceGains = exposure?.whiteBalanceGains
  }

  /// Absent fields are fine (older recorders); present ones must be physical.
  public var exposureIsValid: Bool {
    if let d = exposureDurationS, !(d.isFinite && d > 0 && d <= 1) { return false }
    if let o = exposureOffsetEV, !o.isFinite { return false }
    if let i = iso, !(i.isFinite && i > 0) { return false }
    if let g = whiteBalanceGains, g.count != 3 || !g.allSatisfy({ $0.isFinite && $0 > 0 }) {
      return false
    }
    return true
  }
}

/// One frame's exposure, read from ARCamera and the primary capture device.
public struct CaptureExposure: Equatable, Sendable {
  public var durationS: Double?
  public var offsetEV: Double?
  public var iso: Double?
  public var whiteBalanceGains: [Double]?

  public init(
    durationS: Double? = nil, offsetEV: Double? = nil, iso: Double? = nil,
    whiteBalanceGains: [Double]? = nil
  ) {
    self.durationS = durationS
    self.offsetEV = offsetEV
    self.iso = iso
    self.whiteBalanceGains = whiteBalanceGains
  }
}

/// Which ARKit video format recorded the bundle. `kind` is "4k" or "default".
public struct CaptureVideoFormat: Codable, Equatable, Sendable {
  public var kind: String
  public var width: Int
  public var height: Int
  public var framesPerSecond: Int
  /// Why a default-format scan is not 4K, when 4K was tried and rejected, with what the
  /// probe saw: so we learn what depth ARKit pairs with its 4K format.
  public var fallback: CaptureFormatFallback?

  public init(
    kind: String, width: Int, height: Int, framesPerSecond: Int,
    fallback: CaptureFormatFallback? = nil
  ) {
    self.kind = kind
    self.width = width
    self.height = height
    self.framesPerSecond = framesPerSecond
    self.fallback = fallback
  }
}

/// The 4K probe's evidence: "noDepth" (none within the budget) or "depthAspect".
public struct CaptureFormatFallback: Codable, Equatable, Sendable {
  public var reason: String
  public var imageWidth: Int
  public var imageHeight: Int
  public var depthWidth: Int?
  public var depthHeight: Int?

  public init(
    reason: String, imageWidth: Int, imageHeight: Int, depthWidth: Int? = nil,
    depthHeight: Int? = nil
  ) {
    self.reason = reason
    self.imageWidth = imageWidth
    self.imageHeight = imageHeight
    self.depthWidth = depthWidth
    self.depthHeight = depthHeight
  }
}

/// What the app did to the camera's exposure after metering: "auto", "locked" or "custom"
/// (a capped shutter with ISO raised to compensate), and whether white balance was locked.
public struct CaptureExposureControl: Codable, Equatable, Sendable {
  public var mode: String
  public var whiteBalance: String
  public var durationS: Double?
  public var iso: Double?
  /// How much darker than metered the held exposure is, when ISO ran out (ExposurePlan).
  public var shortfallEV: Double?

  public init(
    mode: String, whiteBalance: String, durationS: Double? = nil, iso: Double? = nil,
    shortfallEV: Double? = nil
  ) {
    self.mode = mode
    self.whiteBalance = whiteBalance
    self.durationS = durationS
    self.iso = iso
    self.shortfallEV = shortfallEV
  }
}

public struct BundleFile: Codable, Equatable, Sendable {
  public var path: String
  public var bytes: UInt64
  public var sha256: String?
  public init(path: String, bytes: UInt64) {
    self.path = path
    self.bytes = bytes
  }
}

public struct CaptureStill: Codable, Sendable {
  public let file: String
  public let blurPixels: Double?
  public var original: String?
  public let frame: CaptureFrame
}

public struct CaptureManifest: Codable, Equatable, Sendable {
  public var version: Int = 1
  public var format: String = "hex-capture"
  public var device: String
  /// UTC ISO 8601, independent of ARKit's monotonic clock.
  public var startedAt: String
  public var frameCount: Int
  public var depthFrameCount: Int
  public var smoothedDepthFrameCount: Int
  public var engine: String?
  public var mode: String?
  public var video: String? = "rgb.mov"
  public var stillLog: String?
  // Ten training views plus one reserved for scoring.
  public static let minimumModelStills = 11
  public var enoughViews: Bool {
    mode != "model" || files.lazy.filter {
      $0.path.hasPrefix("still_") && $0.path.hasSuffix(".jpg")
    }.count >= Self.minimumModelStills
  }
  public var supported: Bool {
    format == "hex-capture" && ((version == 1 && video == "rgb.mov" && (mode ?? "splat") == "splat")
      || (version == 2 && mode == "model" && stillLog == "stills.json"
        && (video == nil || video == "rgb.mov")))
  }
  public var frameLog: String = "frames.jsonl"
  public var liveSplat: String?
  public var locationLog: String?
  public var location: CaptureLocation?
  public var videoFormat: CaptureVideoFormat?
  public var exposureControl: CaptureExposureControl?
  /// Every payload file, excluding manifest.json itself.
  public var files: [BundleFile]
  /// Older transport manifests may name a preview-only mesh here.
  public var fromLive: [String]?
  public var recovered: Recovery?

  public struct Recovery: Codable, Equatable, Sendable {
    public let stage, code: String?
    public let rowsDropped, samplesWithoutRows: Int
    public let duration: Double

    public init(stage: String?, code: String?, rowsDropped: Int, samplesWithoutRows: Int, duration: Double) {
      self.stage = stage
      self.code = code
      self.rowsDropped = rowsDropped
      self.samplesWithoutRows = samplesWithoutRows
      self.duration = duration
    }
  }

  /// Append-only local continuations. They grow after Stop, so their size is never
  /// checked and they are never archived, even when an older build listed them.
  public static let mutableMembers: Set<String> = ["lifecycle.jsonl"]
  public var transported: CaptureManifest {
    var copy = self
    copy.files.removeAll { Self.mutableMembers.contains($0.path) }
    return copy
  }
}

/// Serial use only. A manifest is published only after video finalization succeeds.
public final class CaptureBundleWriter {
  public let directory: URL
  private let device: String
  private let startedAt: String
  private let log: FileHandle
  // Never omit required frame, depth, still or movie members. Failed optional files
  // stay on disk as evidence, outside the immutable transport inventory.
  public enum Sidecar: String {
    case location = "location.jsonl", details = "capture-info.json", mesh = "mesh.ply"
    case session = "session.jsonl", binary = "session.bin", shutters = "shutters.bin"
  }
  private var omitted = Set<String>()
  public func omit(_ file: Sidecar) {
    omitted.insert(file.rawValue)
    if file == .location {
      try? locationLog?.close()
      locationLog = nil
      location = nil
    }
  }

  private var locationLog: FileHandle?
  private var location: CaptureLocation?
  private var stills: [CaptureStill] = []
  private var count = 0
  private var depthCount = 0
  private var smoothedCount = 0
  private var lastTimestamp: Double = -1
  private var closed = false
  /// Recorded into the manifest when set; older recorders leave both out.
  public var videoFormat: CaptureVideoFormat?
  public var exposureControl: CaptureExposureControl?

  public init(directory: URL, device: String, startedAt: Date = Date()) throws {
    guard !FileManager.default.fileExists(atPath: directory.path) else {
      throw CaptureError.invalidFile
    }
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    self.directory = directory
    self.device = device
    self.startedAt = ISO8601DateFormatter().string(from: startedAt)
    let url = directory.appendingPathComponent("frames.jsonl")
    guard FileManager.default.createFile(atPath: url.path, contents: nil) else {
      throw CaptureError.invalidFile
    }
    log = try FileHandle(forWritingTo: url)
  }

  deinit {
    try? log.close()
    try? locationLog?.close()
  }

  public func appendLocation(_ fix: CaptureLocation) throws {
    guard !closed else { throw CaptureError.closed }
    guard fix.isValid else { throw CaptureError.invalidFrame }
    guard !omitted.contains(Sidecar.location.rawValue) else { return }
    if locationLog == nil {
      let url = directory.appendingPathComponent("location.jsonl")
      guard FileManager.default.createFile(atPath: url.path, contents: nil) else {
        throw CaptureError.invalidFile
      }
      locationLog = try FileHandle(forWritingTo: url)
    }
    var data = try JSONEncoder().encode(fix)
    data.append(10)
    guard let locationLog else { throw CaptureError.invalidFile }
    try locationLog.write(contentsOf: data)
    if fix.improves(location) { location = fix }
  }

  public func append(_ frame: CaptureFrame) throws {
    guard !closed else { throw CaptureError.closed }
    guard frame.index == count, frame.timestamp.isFinite, frame.timestamp > lastTimestamp,
      count > 0 || frame.timestamp == 0, frame.transform.count == 16,
      frame.intrinsics.count == 9, frame.transform.allSatisfy(\.isFinite),
      frame.intrinsics.allSatisfy(\.isFinite), frame.imageWidth > 0, frame.imageHeight > 0,
      frame.exposureIsValid
    else { throw CaptureError.invalidFrame }
    for reference in [frame.depth, frame.smoothedDepth].compactMap({ $0 }) {
      guard (1...4096).contains(reference.width), (1...4096).contains(reference.height) else {
        throw CaptureError.invalidFrame
      }
      try validateFile(reference.file, reference, .depth)
      try validateFile(reference.confidence, reference, .confidence)
    }
    var data = try JSONEncoder().encode(frame)
    data.append(10)
    try log.write(contentsOf: data)
    count += 1
    lastTimestamp = frame.timestamp
    if frame.depth != nil { depthCount += 1 }
    if frame.smoothedDepth != nil { smoothedCount += 1 }
  }

  private func validateFile(_ name: String, _ ref: DepthReference, _ codec: DepthCodec) throws {
    let url = directory.appendingPathComponent(name)
    guard Self.safeName(name),
      let size = try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber
    else { throw CaptureError.invalidFile }
    if name.hasSuffix(codec.suffix) {
      guard size.uint64Value <= codec.limit(width: ref.width, height: ref.height) else {
        throw CaptureError.invalidFile
      }
      _ = try codec.inflate(Data(contentsOf: url), width: ref.width, height: ref.height)
    } else {
      let step = codec == .confidence ? 1 : (name.hasSuffix(".f32") ? 4 : 2)
      guard !name.hasSuffix(DepthCodec.depth.suffix), !name.hasSuffix(DepthCodec.confidence.suffix),
        size.uint64Value == ref.width * ref.height * step
      else { throw CaptureError.invalidFile }
    }
  }

  public static func safeName(_ name: String) -> Bool {
    !name.isEmpty && name.utf8.count < 100 && name != "." && name != ".."
      && name.unicodeScalars.allSatisfy {
        CharacterSet(
          charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
        ).contains($0)
      }
  }

  public func appendStill(_ frame: CaptureFrame, blurPixels: Double, jpeg: Data) throws {
    guard !closed, frame.index == stills.count, frame.trackingState == "normal",
      frame.timestamp.isFinite, frame.timestamp >= 0, frame.timestamp > (stills.last?.frame.timestamp ?? -1),
      frame.exposureIsValid, frame.exposureDurationS != nil, frame.transform.count == 16,
      frame.intrinsics.count == 9, frame.imageWidth > 0, frame.imageHeight > 0,
      blurPixels.isFinite, (0..<2).contains(blurPixels), !jpeg.isEmpty
    else { throw CaptureError.invalidFrame }
    try store(frame, jpeg: jpeg, blur: blurPixels, original: nil)
  }

  /// Area mode has one calibrated observation per derivative and no continuous video timeline.
  /// Apple's quality decisions are opaque. Never synthesize a blur score or exposure.
  public func appendArea(_ frame: CaptureFrame, original: String, jpeg: Data) throws {
    guard !closed, count == stills.count, frame.index == count, frame.trackingState == "normal",
      Self.safeName(original), original.hasPrefix("area_"), !jpeg.isEmpty,
      frame.depth == nil, frame.smoothedDepth == nil,
      FileManager.default.fileExists(atPath: directory.appendingPathComponent(original).path)
    else { throw CaptureError.invalidFrame }
    try append(frame)
    try store(frame, jpeg: jpeg, blur: nil, original: original)
  }

  private func store(_ frame: CaptureFrame, jpeg: Data, blur: Double?, original: String?) throws {
    let name = String(format: "still_%08d.jpg", stills.count)
    try jpeg.write(to: directory.appendingPathComponent(name), options: .atomic)
    stills.append(CaptureStill(file: name, blurPixels: blur, original: original, frame: frame))
    // Publish only complete JPEGs. An interruption leaves the preceding
    // metadata prefix readable, even during replacement.
    try JSONEncoder().encode(stills).write(
      to: directory.appendingPathComponent("stills.json"), options: .atomic)
  }

  public func finish(model: Bool = false, video: Bool = true,
    locationFailure: ((any Error) -> Void)? = nil) throws -> CaptureManifest {
    guard !closed, count > 0 else { throw CaptureError.incomplete }
    guard model == !stills.isEmpty, model || video else { throw CaptureError.incomplete }
    do {
      try locationLog?.synchronize()
      try locationLog?.close()
    } catch {
      guard let locationFailure else { throw error }
      omit(.location)
      locationFailure(error)
    }
    try log.synchronize()
    try log.close()
    closed = true
    let urls = try FileManager.default.contentsOfDirectory(
      at: directory, includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey])
    // Room failures can start the mutable continuation even before Stop.
    let files = try urls.filter {
      !CaptureManifest.mutableMembers.contains($0.lastPathComponent)
        && !omitted.contains($0.lastPathComponent)
    }.map { url -> BundleFile in
      let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
      guard Self.safeName(url.lastPathComponent), values.isRegularFile == true,
        values.isSymbolicLink != true
      else { throw CaptureError.invalidFile }
      guard let size = try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber
      else { throw CaptureError.invalidFile }
      return BundleFile(path: url.lastPathComponent, bytes: size.uint64Value)
    }.sorted { $0.path < $1.path }
    guard files.contains(where: { $0.path == "rgb.mov" && $0.bytes > 0 }) == video else {
      throw CaptureError.incomplete
    }
    let area = stills.first?.original != nil
    guard stills.allSatisfy({ ($0.original != nil) == area }),
      !area || (!video && files.contains(where: { $0.path == "area.json" }) && count == stills.count)
    else { throw CaptureError.incomplete }
    let manifest = CaptureManifest(
      version: model ? 2 : 1, device: device, startedAt: startedAt, frameCount: count,
      depthFrameCount: depthCount, smoothedDepthFrameCount: smoothedCount,
      engine: model ? (area ? "area" : "triangles") : nil, mode: model ? "model" : "splat", video: video ? "rgb.mov" : nil,
      stillLog: model ? "stills.json" : nil,
      liveSplat: files.contains(where: { $0.path == "livesplat.ply" }) ? "livesplat.ply" : nil,
      locationLog: locationLog == nil ? nil : "location.jsonl", location: location,
      videoFormat: videoFormat, exposureControl: exposureControl, files: files)
    try JSONEncoder().encode(manifest).write(
      to: directory.appendingPathComponent("manifest.json"), options: .atomic)
    return manifest
  }
}

extension CaptureManifest {
  public init(device: String, startedAt: Date, frames: [CaptureFrame], files: [BundleFile],
    location: CaptureLocation?, recovered: Recovery) {
    self.init(device: device, startedAt: ISO8601DateFormatter().string(from: startedAt),
      frameCount: frames.count, depthFrameCount: frames.count { $0.depth != nil },
      smoothedDepthFrameCount: frames.count { $0.smoothedDepth != nil }, mode: "splat",
      locationLog: files.contains { $0.path == "location.jsonl" } ? "location.jsonl" : nil,
      location: location, files: files, recovered: recovered)
  }
}
