import Capture
import Foundation
import Networking

public enum UploadError: Error {
  case invalidPlan, invalidState, changedArchive, missingLocation
  case http(Int, detail: String? = nil)
  case missingETag, invalidURL, missingCredentials
  /// The server lost members this archive left out (a 409 `archive_incomplete`).
  /// Only a rebuilt archive with no omissions can finish this bundle.
  case archiveIncomplete

  public static func isPermanent(_ error: any Error) -> Bool {
    (error as? UploadError)?.permanent ?? (error is DecodingError || error is CaptureError)
  }

  var permanent: Bool {
    switch self {
    case .http(401, _): return false  // Signing in again fixes it.
    case .http(let status, _): return (400...499).contains(status) && !RetryPolicy.retryable(status: status)
    case .missingCredentials, .missingETag: return false
    case .invalidPlan, .invalidState, .changedArchive, .missingLocation, .invalidURL, .archiveIncomplete:
      return true
    }
  }
}

/// Why an upload stopped for now. Persisted with the state, so it survives a relaunch.
public enum UploadPause: String, Codable, Sendable {
  case network, server, interrupted, phoneFull, signIn, unknown

  init(_ error: any Error) {
    if case UploadError.missingCredentials = error { self = .signIn; return }
    if case UploadError.http(401, _) = error { self = .signIn; return }
    // Status 0 is a part PUT that never got an answer, or whose signed address lapsed.
    if case UploadError.http(let status, _) = error { self = status == 0 ? .interrupted : .server; return }
    if error is UploadError { self = .interrupted; return }
    let cause = error as NSError
    let full = [(NSCocoaErrorDomain, CocoaError.fileWriteOutOfSpace.rawValue), (NSPOSIXErrorDomain, Int(ENOSPC))]
    let causes = [cause, cause.userInfo[NSUnderlyingErrorKey] as? NSError].compactMap { $0 }
    if causes.contains(where: { found in full.contains { $0.0 == found.domain && $0.1 == found.code } }) {
      self = .phoneFull
    } else { self = error is URLError ? .network : .unknown }
  }
}

/// Geographic capture placement. ARKit's local origin is never treated as GPS.
public struct BundlePlacement: Codable, Equatable, Sendable {
  public let lat: Double
  public let lon: Double
  public let uncertaintyM: Double

  public init(latitude: Double, longitude: Double, uncertaintyM: Double) throws {
    guard latitude.isFinite, longitude.isFinite, uncertaintyM.isFinite,
      (-90...90).contains(latitude), (-180...180).contains(longitude), uncertaintyM > 0
    else { throw UploadError.invalidState }
    lat = latitude
    lon = longitude
    self.uncertaintyM = uncertaintyM
  }
}

/// GPS from the immutable bundle is the default. Explicit placement remains available.
public enum BundlePlacementSource: Sendable {
  case bundleGPS
  case explicit(BundlePlacement)

  public func resolve(archive: URL, siteID: UUID?) throws -> BundlePlacement? {
    try resolve(manifest: CaptureArchive.readManifest(from: archive), siteID: siteID)
  }

  func resolve(manifest source: @autoclosure () throws -> CaptureManifest, siteID: UUID?) throws -> BundlePlacement? {
    switch self {
    case .explicit(let placement): return placement
    case .bundleGPS:
      let manifest = try source()
      if let fix = manifest.location, fix.isValid, fix.horizontalAccuracyM > 0 {
        return try BundlePlacement(
          latitude: fix.lat, longitude: fix.lon, uncertaintyM: fix.horizontalAccuracyM)
      }
      // A repair has no place picker. Upload under the original scan id without
      // inventing a location when both GPS and the site record were lost.
      guard siteID != nil || manifest.recovered != nil else { throw UploadError.missingLocation }
      return nil
    }
  }
}

public struct UploadChunk: Codable, Equatable, Sendable {
  public let partNumber: Int
  public let offset: UInt64
  public let bytes: UInt64
}

public struct ChunkPlan: Sendable {
  public let totalBytes: UInt64
  public let partSize: UInt64
  public let count: Int

  public init(totalBytes: UInt64, partSize: UInt64) throws {
    guard totalBytes > 0, partSize >= 5 * 1024 * 1024 else { throw UploadError.invalidPlan }
    let count = 1 + (totalBytes - 1) / partSize
    guard count <= 10_000 else { throw UploadError.invalidPlan }
    self.totalBytes = totalBytes
    self.partSize = partSize
    self.count = Int(count)
  }

  public func chunk(_ part: Int) throws -> UploadChunk {
    guard (1...count).contains(part) else { throw UploadError.invalidPlan }
    let offset = UInt64(part - 1) * partSize
    return UploadChunk(partNumber: part, offset: offset, bytes: min(partSize, totalBytes - offset))
  }
}

public struct CompletedPart: Codable, Equatable, Sendable {
  public var partNumber: Int
  public var etag: String
}

public struct UploadState: Codable, Equatable, Sendable {
  public var version = 1
  var virtualArchive: Bool?
  // A repaired archive keeps its live scan id but must never adopt the daemon's
  // outstanding parts or callbacks for an earlier archive under that id.
  var recoverySession: UUID?
  public var sessionIdentifier: String {
    "hex.bundle." + bundleID.uuidString.lowercased() + (recoverySession.map { "." + $0.uuidString } ?? "")
  }
  var meter: UploadMeter?
  public var bytesPerSecond: Double? { meter?.rate(now: Date()) }
  public var bundleID: UUID
  public var name: String
  public var totalBytes: UInt64
  public var placement: BundlePlacement?
  public var siteID: UUID?
  public var apiBase: String?
  public var captureID: String?
  public var fileID: String?
  private var multipartID: String?
  public var partSize: UInt64?
  public var completed: [CompletedPart] = []
  public var jobID: String?
  /// Set only after the server acknowledges the completed archive. Optional for v1 files.
  public var storedInCloud: Bool?
  public var lastError: String?
  // A background window can receive the 409 without a waiting resume() caller.
  public private(set) var archiveIncomplete: Bool?
  public private(set) var paused: Bool?
  public private(set) var pauseReason: UploadPause?
  /// When each started part's signed URL lapses, so a relaunch can re-sign a part that
  /// would only 403. Cleared per part on acknowledgement.
  public private(set) var signedUntil: [Int: Date]?

  // A late delegate callback must never retire the replacement PUT for the same part.
  private var attempts: [Int: UUID]?

  mutating func starting(_ parts: [Int], now: Date = Date()) {
    if meter == nil { meter = UploadMeter(now: now) }
    if attempts == nil { attempts = [:] }
    for part in parts {
      if attempts?[part] != nil { meter?.retries += 1 }
      attempts?[part] = UUID()
    }
  }

  func taskDescription(for part: Int) -> String {
    // Older builds put only the part number in the background session.
    guard let attempt = attempts?[part] else { return String(part) }
    return "\(part):\(attempt.uuidString)"
  }

  static func partNumber(_ description: String) -> Int? {
    Int(description.prefix { $0 != ":" })
  }

  // Persist categories only. Transport errors can include the full signed URL.
  mutating func record(_ error: any Error) {
    // A malformed manifest in the immutable archive cannot recover on retry.
    if case UploadError.archiveIncomplete = error { archiveIncomplete = true }
    let permanent = UploadError.isPermanent(error)
    lastError = permanent ? "Upload failed" : nil
    paused = permanent ? nil : true
    pauseReason = permanent ? nil : UploadPause(error)
  }

  mutating func clearInterruption() {
    lastError = nil
    paused = nil
    pauseReason = nil
  }

  // A restart keeps the file UUID but replaces the provider upload. ETags
  // from a different (or unknown legacy) multipart cannot complete this one.
  mutating func resumeMultipart(_ id: String) {
    guard multipartID != id else { return }
    multipartID = id
    meter = nil
    completed.removeAll()
    partSize = nil
    signedUntil = nil
    attempts = nil
  }

  mutating func signed(_ parts: [Int], until: Date) {
    var map = signedUntil ?? [:]
    for part in parts { map[part] = until }
    signedUntil = map.isEmpty ? nil : map
  }

  public var progress: Double {
    totalBytes > 0 ? Double(confirmedBytes) / Double(totalBytes) : 0
  }

  public var confirmedBytes: UInt64 {
    if uploadComplete { return totalBytes }
    guard let size = partSize, size > 0, totalBytes > 0 else { return 0 }
    return completed.reduce(UInt64(0)) { sum, part in
      guard part.partNumber > 0, UInt64(part.partNumber - 1) <= (totalBytes - 1) / size else {
        return sum
      }
      let offset = UInt64(part.partNumber - 1) * size
      return sum + min(size, totalBytes - offset, totalBytes - sum)
    }
  }

  public var progressLabel: String {
    let percent = progress >= 1 ? 100 : min(99, Int((progress * 100).rounded()))
    return "\(percent)%"
  }

  public var transferLabel: String {
    if lastError != nil { return "Failed · Upload failed" }
    return paused == true ? "Paused · \(progressLabel)" : "Uploading \(progressLabel)"
  }

  public var uploadComplete: Bool { storedInCloud == true || jobID != nil }

  public init(bundleID: UUID = UUID(), name: String, totalBytes: UInt64) throws {
    guard totalBytes > 0, !name.isEmpty else { throw UploadError.invalidState }
    self.bundleID = bundleID
    self.name = name
    self.totalBytes = totalBytes
  }

  public init(from decoder: Decoder) throws {
    let values = try decoder.container(keyedBy: CodingKeys.self)
    meter = try values.decodeIfPresent(UploadMeter.self, forKey: .meter)
    virtualArchive = try values.decodeIfPresent(Bool.self, forKey: .virtualArchive)
    recoverySession = try values.decodeIfPresent(UUID.self, forKey: .recoverySession)
    version = try values.decode(Int.self, forKey: .version)
    bundleID = try values.decode(UUID.self, forKey: .bundleID)
    name = try values.decode(String.self, forKey: .name)
    totalBytes = try values.decode(UInt64.self, forKey: .totalBytes)
    placement = try values.decodeIfPresent(BundlePlacement.self, forKey: .placement)
    siteID = try values.decodeIfPresent(UUID.self, forKey: .siteID)
    apiBase = try values.decodeIfPresent(String.self, forKey: .apiBase)
    captureID = try values.decodeIfPresent(String.self, forKey: .captureID)
    multipartID = try values.decodeIfPresent(String.self, forKey: .multipartID)
    fileID = try values.decodeIfPresent(String.self, forKey: .fileID)
    partSize = try values.decodeIfPresent(UInt64.self, forKey: .partSize)
    completed = try values.decodeIfPresent([CompletedPart].self, forKey: .completed) ?? []
    // Validate the legacy field on disk, but never display its presign watermark.
    enum Legacy: CodingKey { case serverProgress }
    let legacy = try decoder.container(keyedBy: Legacy.self)
    guard (0...1).contains(try legacy.decodeIfPresent(Double.self, forKey: .serverProgress) ?? 0)
    else { throw UploadError.invalidState }
    jobID = try values.decodeIfPresent(String.self, forKey: .jobID)
    storedInCloud = try values.decodeIfPresent(Bool.self, forKey: .storedInCloud)
    lastError = try values.decodeIfPresent(String.self, forKey: .lastError)
    archiveIncomplete = try values.decodeIfPresent(Bool.self, forKey: .archiveIncomplete)
    paused = try values.decodeIfPresent(Bool.self, forKey: .paused)
    // A newer build's reason must not make an older one refuse the upload.
    pauseReason = try values.decodeIfPresent(String.self, forKey: .pauseReason).flatMap(UploadPause.init)
    attempts = try values.decodeIfPresent([Int: UUID].self, forKey: .attempts)
    signedUntil = try values.decodeIfPresent([Int: Date].self, forKey: .signedUntil)
  }

  public mutating func acknowledge(part: Int, etag: String, now: Date = Date()) throws {
    guard let partSize, !etag.isEmpty, etag.count <= 128 else { throw UploadError.invalidState }
    let chunk = try ChunkPlan(totalBytes: totalBytes, partSize: partSize).chunk(part)
    if !completed.contains(where: { $0.partNumber == part }) {
      meter?.confirmed(chunk.bytes, now: now)
    }
    completed.removeAll { $0.partNumber == part }
    completed.append(CompletedPart(partNumber: part, etag: etag))
    completed.sort { $0.partNumber < $1.partNumber }
    attempts?[part] = nil
    if attempts?.isEmpty == true { attempts = nil }
    signedUntil?[part] = nil
    if signedUntil?.isEmpty == true { signedUntil = nil }
    clearInterruption()
  }

  static let windowSize = 32

  public func nextPart() throws -> Int? { try nextWindow().first }

  // The server signs a contiguous range. Already acknowledged parts within
  // that range still consume slots, but must not be uploaded again. `started`
  // are parts already running from an earlier window of the same pass.
  func nextWindow(excluding started: Set<Int> = []) throws -> [Int] {
    guard let partSize else { throw UploadError.invalidState }
    let plan = try ChunkPlan(totalBytes: totalBytes, partSize: partSize)
    let done = Set(completed.map(\.partNumber))
    guard done.count == completed.count,
      completed.allSatisfy({ (1...plan.count).contains($0.partNumber) && !$0.etag.isEmpty })
    else { throw UploadError.invalidState }
    let open = { (part: Int) in !done.contains(part) && !started.contains(part) }
    guard let first = (1...plan.count).first(where: open) else { return [] }
    let last = min(plan.count, first + Self.windowSize - 1)
    return Array((first...last).filter(open).prefix(max(0, PartLedger.stageLimit - started.count)))
  }

  public func save(to url: URL) throws {
    try JSONEncoder().encode(self).write(to: url, options: .atomic)
  }

  public static func load(from url: URL) throws -> UploadState {
    let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
    guard info.isRegularFile == true, info.isSymbolicLink != true,
      let bytes = info.fileSize, bytes <= 8 << 20 else { throw UploadError.invalidState }
    var state = try JSONDecoder().decode(Self.self, from: Data(contentsOf: url))
    guard state.version == 1, state.totalBytes > 0, !state.name.isEmpty else { throw UploadError.invalidState }
    if state.partSize != nil { _ = try state.nextPart() }
    else if !state.completed.isEmpty { throw UploadError.invalidState }
    // The previous build used this single category for every interruption.
    if state.lastError == "Upload needs retry" {
      state.lastError = nil
      state.paused = true
    }
    return state
  }
}
