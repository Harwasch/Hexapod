import Foundation
import LiveLink
import Networking
import Upload
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// `GET /scenes/{sceneId}/scans/{scanId}/progress` (live-clarity contracts §2).
struct ScanProgress: Decodable, Sendable, Equatable {
  struct Step: Decodable, Sendable, Equatable {
    let step: String
    let fraction: Double?
    let failedStep: String?
    let error: String?
  }
  let step: String
  let fraction: Double?
  let failedStep: String?
  let error: String?
  /// The build's own stage ("aligning", "first", "final"), 0...1 within it, the seconds it
  /// has left, and its pace ("waiting", "running", "slow", "restarting"). Nil before a build.
  var stages: [String]?
  var stage: String?
  var stageFraction: Double?
  var remainingS: Int?
  var pace: String?
  /// A running Make it better job, same shape.
  let improve: Step?
}

/// The post-scan step bar: Upload, Align, First model, Final model, then Ready. Labels only.
struct BuildStatus: Equatable, Sendable {
  enum Stage: Int, CaseIterable, Sendable { case upload, align, first, final, ready }
  let stage: Stage
  let label: String
  /// 0...1 within the stage, when known.
  let fraction: Double?
  let failed: Bool
  /// Taking far longer than past builds, or between two workers.
  var held = false
  /// A build without a first model has no such step.
  var steps: [Stage] = [.upload, .align, .first, .final]

  static func timeLeft(_ seconds: Double) -> String {
    (seconds < 60 ? String(format: "%.0f s", max(1, ceil(seconds)))
      : String(format: "%.0f min", ceil(seconds / 60))) + " left"
  }

  /// "First model 40% · 3 min left": the same words as the web's bar.
  static func building(_ server: ScanProgress) -> Self? {
    let stage: Stage, name: String
    switch server.stage {
    case "aligning": (stage, name) = (.align, "Aligning photos")
    case "first": (stage, name) = (.first, "First model")
    case "final": (stage, name) = (.final, "Final model")
    default: return nil
    }
    let fraction = server.stageFraction.flatMap { $0.isFinite ? min(1, max(0, $0)) : nil }
    var label = name
    if let fraction { label += String(format: " %.0f%%", fraction * 100) }
    switch server.pace {
    case "waiting": label = "Waiting to start"
    case "restarting": label = "Restarting"
    case "slow": label += " · slow"
    default: if let left = server.remainingS { label += " · " + timeLeft(Double(left)) }
    }
    var status = Self(stage: stage, label: label, fraction: fraction, failed: false)
    status.held = server.pace == "slow" || server.pace == "restarting"
    if server.stages?.contains("first") == false { status.steps = [.upload, .align, .final] }
    return status
  }

  static func failure(_ step: String?) -> Self {
    switch step {
    case "aligning": Self(stage: .align, label: "Alignment failed", fraction: nil, failed: true)
    case "meshing": Self(stage: .final, label: "Mesh failed", fraction: nil, failed: true)
    case "texturing": Self(stage: .final, label: "Texturing failed", fraction: nil, failed: true)
    default: Self(stage: .upload, label: "Upload failed", fraction: nil, failed: true)
    }
  }

  static func pauseLabel(_ reason: UploadPause?) -> String {
    switch reason {
    case .network: "Paused · no connection"
    case .server: "Paused · server busy"
    case .interrupted: "Paused · upload interrupted"
    case .phoneFull: "Paused · iPhone storage full"
    case .signIn: "Paused · sign in"
    case .unknown, nil: "Upload paused"
    }
  }

  static func speedAndTime(rate: Double?, remaining: UInt64) -> String {
    guard let rate, rate.isFinite, rate > 0, remaining > 0 else { return "" }
    let seconds = ceil(Double(remaining) / rate)
    let speed = rate < 50_000 ? "<0.1" : String(format: "%.1f", rate / 1_000_000)
    return " · \(speed) MB/s · \(timeLeft(seconds))"
  }

  /// Local transfer state is the truth until the archive is stored; then the server's steps.
  /// `started` is false until an upload state exists.
  static func of(upload: UploadPresentation, started: Bool, offline: Bool,
    server: ScanProgress?) -> Self {
    if let server {
      if server.step != "failed", server.step != "ready", let build = building(server) { return build }
      switch server.step {
      case "failed": return failure(server.failedStep)
      case "aligning": return Self(stage: .align, label: "Aligning photos", fraction: server.fraction, failed: false)
      case "meshing": return Self(stage: .final, label: "Final model", fraction: server.fraction, failed: false)
      case "texturing": return Self(stage: .final, label: "Final model", fraction: server.fraction, failed: false)
      case "ready": return Self(stage: .ready, label: "Ready", fraction: 1, failed: false)
      default: break
      }
    }
    switch upload.phase {
    case .stored: return Self(stage: .upload, label: "Uploading 100%", fraction: 1, failed: false)
    case .failed: return failure("uploading")
    case .paused, .uploading:
      if offline { return Self(stage: .upload, label: "Waiting for network", fraction: upload.progress, failed: false) }
      if !started { return Self(stage: .upload, label: "Preparing", fraction: nil, failed: false) }
      if upload.phase == .paused {
        return Self(stage: .upload, label: pauseLabel(upload.pause), fraction: upload.progress, failed: false)
      }
      return Self(stage: .upload, label: "Uploading \(upload.percent)" + upload.speedAndTime, fraction: upload.progress, failed: false)
    }
  }
}

/// `GET /scenes/{sceneId}/scans/{scanId}/improve-options` (contracts §3).
struct ImproveOption: Decodable, Sendable, Equatable, Identifiable {
  let id: String
  let label: String
  let usd: [Double]
  let minutes: Int
  var needsFocus: Bool?

  var price: String {
    func amount(_ value: Double) -> String {
      value < 10 && value != value.rounded() ? String(format: "%.2f", value) : String(format: "%.0f", value)
    }
    guard let low = usd.first, let high = usd.last, low.isFinite, high.isFinite else { return "" }
    return low == high ? "$" + amount(low) : "$" + amount(low) + "–" + amount(high)
  }
}

struct ImproveOptions: Decodable, Sendable { let options: [ImproveOption] }

/// A focus area for "Focus area", in the scan's own ARKit frame (metres).
struct ImproveFocus: Encodable, Sendable, Equatable {
  let center: [Double]
  let radiusM: Double
}

/// The automatic build after Stop is submitted once. A failure is retried on its own only
/// when the request certainly never reached the server, so a lost reply cannot start two.
enum AutoBuild {
  static func retriesAutomatically(_ error: any Error) -> Bool {
    if let error = error as? URLError {
      return [.notConnectedToInternet, .cannotFindHost, .cannotConnectToHost, .dnsLookupFailed,
        .internationalRoamingOff, .dataNotAllowed].contains(error.code)
    }
    if let error = error as? RoomResponseError { return error.status == 404 }
    return false
  }
}

/// Upload progress the server cannot see on its own: at most one POST every two seconds.
struct UploadProgressReporter: Sendable {
  static let interval = 2.0
  private var last: (time: Double, fraction: Double)?
  func delay(now: Double) -> Double { max(0, (last?.time ?? 0) + Self.interval - now) }
  mutating func due(fraction: Double, now: Double) -> Bool {
    guard fraction.isFinite, (0...1).contains(fraction) else { return false }
    if let last, now - last.time < Self.interval || last.fraction == fraction { return false }
    last = (now, fraction)
    return true
  }
}

extension SceneHTTP {
  private static func scanURL(_ root: URL, scene: UUID, scan: String, _ tail: String) -> URL {
    root.appendingPathComponent(scene.uuidString + "/scans/" + scan + "/" + tail)
  }

  /// A phone key sees only its own scans, and the API knows the phone by this header:
  /// without it every scan route below answers 404 to a phone key.
  private static func phoneRequest(_ url: URL, root: URL, configuration: ServiceConfiguration,
    method: String = "POST") -> URLRequest {
    var built = Self.request(url, token: configuration.writeToken, method: method)
    built.setValue(PhoneHistory.instance(for: root), forHTTPHeaderField: PhoneHistory.header)
    return built
  }

  /// The automatic build: quality omitted, so the server picks its recipe (contracts §1).
  /// A server from before the automatic recipe rejects the body (422): it gets one build
  /// at High, the old equivalent of a good build, and no further tries.
  static func buildAutomatically(scanID: String, sceneID: UUID, configuration: ServiceConfiguration,
    transport: any APITransport = URLSessionAPITransport()) async throws -> SceneDecision {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    var post = phoneRequest(root.appendingPathComponent(sceneID.uuidString + "/build"), root: root,
      configuration: configuration)
    post.httpBody = try JSONSerialization.data(withJSONObject: ["scanId": scanID, "keepImproving": false])
    do {
      let data = try await grant(post, expected: 200, transport: transport)
      return try JSONDecoder().decode(SceneDecision.self, from: data)
    } catch let error as RoomResponseError where error.status == 422 {
      return try await build(ScanBuild(quality: .high, keepImproving: false), scanID: scanID, sceneID: sceneID,
        configuration: configuration, transport: transport)
    }
  }

  static func progress(scanID: String, sceneID: UUID, configuration: ServiceConfiguration,
    transport: any APITransport = URLSessionAPITransport()) async throws -> ScanProgress {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    let get = phoneRequest(scanURL(root, scene: sceneID, scan: scanID, "progress"), root: root,
      configuration: configuration, method: "GET")
    return try JSONDecoder().decode(ScanProgress.self, from: try await grant(get, expected: 200, transport: transport))
  }

  static func reportUpload(_ fraction: Double, confirmedBytes: UInt64, bytesPerSecond: Double?,
    scanID: String, sceneID: UUID,
    configuration: ServiceConfiguration, transport: any APITransport = URLSessionAPITransport()) async throws {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    var post = phoneRequest(scanURL(root, scene: sceneID, scan: scanID, "upload-progress"), root: root,
      configuration: configuration)
    struct Sample: Encodable {
      let fraction: Double
      let confirmedBytes: UInt64
      let bytesPerSecond: Double?
    }
    post.httpBody = try JSONEncoder().encode(Sample(fraction: fraction,
      confirmedBytes: confirmedBytes, bytesPerSecond: bytesPerSecond))
    let (_, response) = try await transport.data(for: post)
    guard (200...299).contains(response.statusCode) else { throw RoomResponseError(status: response.statusCode) }
  }

  static func improveOptions(scanID: String, sceneID: UUID, configuration: ServiceConfiguration,
    transport: any APITransport = URLSessionAPITransport()) async throws -> [ImproveOption] {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    let get = phoneRequest(scanURL(root, scene: sceneID, scan: scanID, "improve-options"), root: root,
      configuration: configuration, method: "GET")
    return try JSONDecoder().decode(ImproveOptions.self, from: try await grant(get, expected: 200, transport: transport)).options
  }

  /// A paid submission: never repeated automatically.
  static func improve(_ option: String, focus: ImproveFocus?, scanID: String, sceneID: UUID,
    configuration: ServiceConfiguration, transport: any APITransport = URLSessionAPITransport()) async throws {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    var post = phoneRequest(scanURL(root, scene: sceneID, scan: scanID, "improve"), root: root,
      configuration: configuration)
    struct Body: Encodable {
      let option: String
      let focus: ImproveFocus?
      func encode(to encoder: any Encoder) throws {
        enum Keys: String, CodingKey { case option, focus }
        var values = encoder.container(keyedBy: Keys.self)
        try values.encode(option, forKey: .option)
        try values.encode(focus, forKey: .focus)  // explicit null when no focus
      }
    }
    post.httpBody = try JSONEncoder().encode(Body(option: option, focus: focus))
    _ = try await grant(post, expected: 202, transport: transport)
  }
}
