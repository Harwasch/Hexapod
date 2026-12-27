import Foundation

public enum Level: String, CaseIterable, Sendable, Codable {
  case idle = "Idle"
  case watch = "Watch"
  case live = "Live"
  case scan = "Scan"

  /// Watch and Idle schedule depth independently of video. Before requesting
  /// paired previews again, let both clocks become due on the same AR frame.
  public func previewDelay(after previous: Level?) -> TimeInterval {
    guard previous == .watch || previous == .idle, self == .scan || self == .live else { return 0 }
    return 1 / Double(PreviewAdmission.maxFPS)
  }

  public var preset: Preset {
    switch self {
    case .idle: Preset(kbps: 100, poses: 10, height: 360, fps: 1, depth: 0)
    case .watch: Preset(kbps: 1000, poses: 30, height: 720, fps: 10, depth: 1)
    case .live, .scan:
      Preset(
        kbps: 5000, poses: 30, height: 1080, fps: 30, depth: 15, mesh: true, raw: self == .scan)
    }
  }
}
public struct Preset: Sendable {
  public let kbps, poses, height, fps, depth: Int
  public var mesh = false, raw = false
}
public struct Dial: Sendable {
  public private(set) var base: Level
  mutating func setBase(_ level: Level) { base = level }
  public var pin: Level?
  private var until: UInt64 = 0
  public init(_ base: Level) { self.base = base }
  public mutating func step(ms: UInt64, difference: Double) -> Level {
    if difference >= 12 { until = ms + 8000 }
    return pin ?? (ms < until && base != .scan ? .live : base)
  }
}
public struct ChangeCheck: Sendable {
  private var previous: [UInt8] = []
  public init() {}
  public mutating func difference(_ samples: [UInt8]) -> Double {
    defer { previous = samples }
    guard !samples.isEmpty, samples.count == previous.count else { return 0 }
    let total = zip(samples, previous).reduce(0) { $0 + abs(Int($1.0) - Int($1.1)) }
    return Double(total) / Double(samples.count)
  }
}
public func clockOffset(sent: Double, remote: Double, received: Double) -> Double {
  remote - (sent + received) / 2
}

public struct Packet: Sendable {
  public enum Kind: UInt8, Sendable { case pose, add, update, remove, depth }
  public let kind: Kind
  public let ms: UInt64
  public var anchor: UInt32 = 0, color: UInt32 = 0
  public var width: UInt16 = 0, height: UInt16 = 0
  public var values: [Float] = []
  public var indices: [UInt16] = []
  public init(_ kind: Kind, ms: UInt64) {
    self.kind = kind
    self.ms = ms
  }
  public var topic: String {
    switch kind {
    case .pose: "pose"
    case .depth: "depth"
    default: "mesh"
    }
  }
  public enum Invalid: Error { case packet }
  private func validate() throws {
    switch kind {
    case .pose: guard values.count == 7 else { throw Invalid.packet }
    case .depth: guard Int(width) * Int(height) == indices.count else { throw Invalid.packet }
    case .add, .update:
      guard values.count.isMultiple(of: 3), indices.count.isMultiple(of: 3),
        values.count / 3 <= 65535, indices.count <= 65535,
        indices.allSatisfy({ Int($0) < values.count / 3 })
      else { throw Invalid.packet }
    case .remove: break
    }
  }
  public func encode() throws -> Data {
    try validate()
    var data = Data([1, kind.rawValue])
    func write<T: FixedWidthInteger>(_ x: T) {
      withUnsafeBytes(of: x.littleEndian) { data.append(contentsOf: $0) }
    }
    write(ms)
    switch kind {
    case .pose: break
    case .remove: write(anchor)
    case .depth:
      write(width)
      write(height)
    case .add, .update:
      write(anchor)
      write(color)
      write(UInt16(values.count / 3))
      write(UInt16(indices.count))
    }
    for value in values { write(value.bitPattern) }
    for i in indices { write(i) }
    return data
  }
  public static func decode(_ data: Data) throws -> Self {
    var cursor = 0
    func read<T: FixedWidthInteger>() throws -> T {
      let size = MemoryLayout<T>.size
      guard cursor + size <= data.count else { throw Invalid.packet }
      defer { cursor += size }
      return data.withUnsafeBytes {
        T(littleEndian: $0.loadUnaligned(fromByteOffset: cursor, as: T.self))
      }
    }
    let version: UInt8 = try read()
    guard version == 1, let kind = Kind(rawValue: try read()) else { throw Invalid.packet }
    var packet = Packet(kind, ms: try read())
    var floats = 0
    var shorts = 0
    switch kind {
    case .pose: floats = 7
    case .remove: packet.anchor = try read()
    case .depth:
      packet.width = try read()
      packet.height = try read()
      shorts = Int(packet.width) * Int(packet.height)
    case .add, .update:
      packet.anchor = try read()
      packet.color = try read()
      let vertices: UInt16 = try read()
      let count: UInt16 = try read()
      floats = 3 * Int(vertices)
      shorts = Int(count)
    }
    guard cursor + floats * 4 + shorts * 2 == data.count else { throw Invalid.packet }
    packet.values = try (0..<floats).map { _ in Float(bitPattern: try read()) }
    packet.indices = try (0..<shorts).map { _ in try read() }
    try packet.validate()
    return packet
  }
}

/// Intrinsics at unit image width and height, independent of preview resolution.
public struct PreviewTiming: Encodable, Sendable {
  public let ms: UInt64
  public let k: [Float]

  public init(
    ms: UInt64, fx: Float, fy: Float, cx: Float, cy: Float, width: Float, height: Float
  ) {
    self.ms = ms
    k = [fx / width, fy / height, cx / width, cy / height]
  }
}

/// The `frame` notice sent with each video frame. `rotation` is the clockwise
/// WebRTC rotation published with it: LiveKit delivers the pixels already
/// turned, so the worker turns them back to match `k` and the depth grid.
///
/// The Swift SDK sends no per-frame user timestamp, and the receiver's frame
/// time does not follow capture time, so `print` (a `LumaPrint` of the pixels
/// handed to the encoder) lets the worker find which notice a decoded frame
/// belongs to. Its depth and pose packets carry the same `ms`.
public struct FrameNotice: Encodable, Sendable {
  public let ms: UInt64
  public let k: [Float]
  public let rotation: Int
  public let print: Data?

  public init(timing: PreviewTiming, rotation: Int, print: [UInt8]? = nil) {
    ms = timing.ms
    k = timing.k
    self.rotation = rotation
    self.print = print.map { Data($0) }
  }
}

/// Mean luma of a 32 x 18 grid of cells over a sensor-space 8-bit plane, row
/// by row. Coarse enough to survive VP8, fine enough to tell frames apart
/// while the phone moves. tools/live `buildup.pairing.luma_print` is the same.
public enum LumaPrint {
  public static let columns = 32, rows = 18

  public static func make(_ base: UnsafeRawPointer, width: Int, height: Int, stride: Int) -> [UInt8] {
    guard width >= columns, height >= rows, stride >= width else { return [] }
    var out = [UInt8]()
    out.reserveCapacity(columns * rows)
    for row in 0..<rows {
      let y0 = row * height / rows, y1 = (row + 1) * height / rows
      for column in 0..<columns {
        let x0 = column * width / columns, x1 = (column + 1) * width / columns
        var sum = 0
        for y in y0..<y1 {
          let line = base.advanced(by: y * stride)
          for x in x0..<x1 { sum += Int(line.load(fromByteOffset: x, as: UInt8.self)) }
        }
        out.append(UInt8((sum + (x1 - x0) * (y1 - y0) / 2) / ((x1 - x0) * (y1 - y0))))
      }
    }
    return out
  }
}

/// Reliable first views while the video decoder is starting.
public struct ScanStill: Encodable, Sendable {
  public let ms: UInt64
  public let k, pose: [Float]
  public let jpeg: Data

  public init(timing: PreviewTiming, pose: [Float], jpeg: Data) {
    self.ms = timing.ms
    self.k = timing.k
    self.pose = pose
    self.jpeg = jpeg
  }
}

public struct RoomResponseError: Error {
  public let status: Int
  public init(status: Int) { self.status = status }
}

public enum RoomLocalError: String, Error { case audioSetup, noBufferCapturer, invalidGrant }

/// Admission, matching, connect and publication share one retry boundary.
/// Each retry asks for a fresh grant (room tokens expire after 10 minutes); the place answer lives in
/// PlaceRequest, so a retry never asks again. Permanent preview errors stop locally.
public struct RoomStartRetry: Sendable {
  private var failures = 0
  private var unknownFailures = 0
  private var deadline: ContinuousClock.Instant?
  private let unknownWindow: Duration?
  public init(unknownWindow: Duration? = nil) { self.unknownWindow = unknownWindow }

  public mutating func connected(for duration: Duration) {
    if duration >= .seconds(30) { failures = 0; unknownFailures = 0; deadline = nil }
  }
  public mutating func next(error: any Error, now: ContinuousClock.Instant = .now) -> Duration? {
    if error is RoomLocalError || error is DecodingError || error is CancellationError { return nil }
    if let error = error as? URLError {
      switch error.code {
      case .timedOut, .cannotFindHost, .cannotConnectToHost, .networkConnectionLost,
        .dnsLookupFailed, .notConnectedToInternet, .internationalRoamingOff, .callIsActive, .dataNotAllowed:
        break
      default: return nil
      }
    } else if !(error is RoomResponseError) {
      if let unknownWindow {
        let end = deadline ?? now + unknownWindow
        deadline = end
        guard now < end, let delay = next(status: nil) else { return nil }
        return min(delay, now.duration(to: end))
      }
      guard unknownFailures < 3 else { return nil }
      unknownFailures += 1
    }
    return next(status: (error as? RoomResponseError)?.status)
  }

  public static func run<Grant>(
    retry policy: RoomStartRetry = RoomStartRetry(),
    sleep: (Duration) async throws -> Void = { try await Task.sleep(for: $0) },
    resolve: () async throws -> Grant,
    stopped: (any Error) -> Void = { _ in },
    attempt: (Grant, (Duration) -> Void) async throws -> Void
  ) async {
    var retry = policy
    var resolved: Grant?
    while !Task.isCancelled {
      do {
        if resolved == nil { resolved = try await resolve() }
        if let resolved { try await attempt(resolved, { retry.connected(for: $0) }) }
        return
      } catch {
        guard !Task.isCancelled, !(error is CancellationError) else { return }
        guard let delay = retry.next(error: error) else { stopped(error); return }
        resolved = nil
        do { try await sleep(delay) } catch { return }
      }
    }
  }

  public mutating func next(status: Int?) -> Duration? {
    if let status, status != 408, status != 429, !(500...599).contains(status) { return nil }
    defer { failures = min(4, failures + 1) }
    return .milliseconds(500 << failures)
  }

  public static func run(
    sleep: (Duration) async throws -> Void = { try await Task.sleep(for: $0) },
    attempt: () async throws -> Void
  ) async {
    await run(sleep: sleep, resolve: { () }) { _, _ in try await attempt() }
  }
}
