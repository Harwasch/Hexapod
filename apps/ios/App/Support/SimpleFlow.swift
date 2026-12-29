import Foundation
import LiveLink
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Camera controls the simple flow (2026-12) moved into Settings. Each is off
/// until turned on there; nothing was deleted. Voice keeps its own key
/// (`ScanPreferences.voice`), now also off by default.
enum CameraExtras {
  /// The Splat/Mesh switch above Record.
  static let mode = "hex.camera.mode"
  static let scanTools = "hex.testing.scanTools"
  /// Older Settings rows (quality, streaming, globe, engines), hidden unless turned on.
  static let advancedSettings = "hex.settings.advanced"

  static func enabled(_ key: String, in defaults: UserDefaults = .standard) -> Bool {
    defaults.bool(forKey: key)
  }
}

/// The website's scan link and the original hex:// links.
enum PairingLink {
  static let scheme = "hex"
  enum Destination: Equatable {
    case pair(String)
    case authorize(String)
  }

  enum Delivery {
    case openURL(URL)
    case browsingWeb(URL?)
  }

  /// iOS can deliver one link twice, including before the camera model exists.
  /// Keep only the normalized code. The browser key never enters view state.
  struct Inbox {
    private var pending: Destination?
    private var presenting: String?
    private var spent: [String: ContinuousClock.Instant] = [:]

    mutating func receive(_ delivery: Delivery) {
      let value: Destination
      switch delivery {
      case .openURL(let url):
        guard let destination = PairingLink.destination(url) else { return }
        value = destination
      case .browsingWeb(let url):
        guard let url, let code = PairingLink.scanCode(from: url) else { return }
        value = .pair(code)
      }
      if case .pair(let code) = value {
        spent = spent.filter { $0.value > .now }
        guard code != presenting, spent[code] == nil else { return }
      }
      pending = value
    }

    mutating func take(active: Bool, ready: Bool) -> Destination? {
      guard active, ready, let pending else { return nil }
      self.pending = nil
      if case .pair(let code) = pending { presenting = code }
      return pending
    }

    mutating func redeemed(_ code: String) {
      // Pairing codes are single use and expire after ten minutes.
      guard let value = PairingLink.normalize(code) else { return }
      spent[value] = .now + .seconds(600)
      if pending == .pair(value) { pending = nil }
    }

    mutating func dismissed() { presenting = nil }
  }

  enum Scan: Equatable {
    case rejected, accepted(Destination)

    init(_ raw: String?) {
      if let raw, let url = URL(string: raw), let result = PairingLink.destination(url) {
        self = .accepted(result)
      } else { self = .rejected }
    }
  }

  enum Action { case pair, dismissAndPair, failed }

  static func action(_ phase: CapturePhase, requested: Bool, training: Bool, saved: Bool,
    hasWriter: Bool = false) -> Action {
    // Area capture owns the camera through export without changing CapturePhase.
    guard !phase.isBusy, !requested, !training, !hasWriter else { return .failed }
    return saved ? .dismissAndPair : .pair
  }

  static func destination(_ url: URL) -> Destination? {
    if let code = code(from: url, host: "authorize") { return .authorize(code) }
    if let code = code(from: url) ?? scanCode(from: url) { return .pair(code) }
    return nil
  }

  /// The website's one QR code: `https://<site>/scan#<place>/<key>/<code>`. The key is for a
  /// phone without the app, so only the code is read.
  static func scanCode(from url: URL) -> String? {
    guard url.scheme?.lowercased() == "https", url.path == "/scan", let fragment = url.fragment
    else { return nil }
    let parts = fragment.split(separator: "/", omittingEmptySubsequences: false)
    guard parts.count == 3, UUID(uuidString: String(parts[0])) != nil, parts[1].hasPrefix("wo_pk_")
    else { return nil }
    return normalize(String(parts[2]))
  }

  static func code(from url: URL, host: String = "pair") -> String? {
    guard url.scheme?.lowercased() == scheme, url.host?.lowercased() == host,
      url.path.isEmpty, url.user == nil, url.password == nil, url.port == nil, url.fragment == nil,
      let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
      items.count == 1, items.first?.name == "code", let raw = items.first?.value
    else { return nil }
    return normalize(raw)
  }

  /// Upper case without separators, look-alikes read as digits, as the API reads it.
  static func normalize(_ raw: String) -> String? {
    let alphabet = Set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
    var value = ""
    for character in raw.uppercased() where !character.isWhitespace && character != "-" {
      switch character {
      case "O": value.append("0")
      case "I", "L": value.append("1")
      default: value.append(character)
      }
    }
    guard value.count == 8, value.allSatisfy({ alphabet.contains($0) }) else { return nil }
    return value
  }
}

struct PairedPlace: Decodable, Sendable, Equatable {
  let placeId: UUID
  let name: String

  /// The place as a "Scan here" target: the next scan names it on admission.
  var target: ScanTarget { ScanTarget(sceneID: placeId, name: name, details: nil, model: false) }
}

enum PairingError: Error, Equatable {
  /// Unknown, used or expired. The laptop can show a new code.
  case invalid
  case unavailable
}

enum PairingHTTP {
  private struct BrowserDetails: Decodable { let label: String }

  private static func browserRequest(_ action: String, code: String, configuration: ServiceConfiguration,
    phone: PhoneInstance) throws -> URLRequest {
    guard let value = PairingLink.normalize(code) else { throw PairingError.invalid }
    guard let root = configuration.sceneRoot else { throw PairingError.unavailable }
    let url = root.deletingLastPathComponent().appendingPathComponent("places/pairing/browser/" + action)
    var post = SceneHTTP.request(url, token: configuration.writeToken)
    post.setValue(PhoneHistory.instance(for: root, using: phone), forHTTPHeaderField: PhoneHistory.header)
    post.httpBody = try JSONSerialization.data(withJSONObject: ["code": value])
    return post
  }

  static func browserLabel(_ code: String, configuration: ServiceConfiguration,
    phone: PhoneInstance = .shared,
    transport: any APITransport = URLSessionAPITransport()) async throws -> String {
    let post = try browserRequest("details", code: code, configuration: configuration, phone: phone)
    let data = try await SceneHTTP.grant(post, expected: 200, transport: transport)
    try Task.checkCancellation()
    return try JSONDecoder().decode(BrowserDetails.self, from: data).label
  }

  /// Only a tap on Approve can bind the browser to this installation.
  static func authorize(_ code: String, configuration: ServiceConfiguration,
    phone: PhoneInstance = .shared,
    transport: any APITransport = URLSessionAPITransport()) async throws {
    let post = try browserRequest("approve", code: code, configuration: configuration, phone: phone)
    try Task.checkCancellation()
    _ = try await SceneHTTP.grant(post, expected: 204, transport: transport)
  }

  /// POST `/places/pairing/redeem` with the phone key and installation id.
  static func redeem(_ code: String, configuration: ServiceConfiguration,
    phone: PhoneInstance = .shared,
    transport: any APITransport = URLSessionAPITransport()) async throws -> PairedPlace {
    guard let value = PairingLink.normalize(code) else { throw PairingError.invalid }
    guard let root = configuration.sceneRoot else { throw PairingError.unavailable }
    let url = root.deletingLastPathComponent().appendingPathComponent("places/pairing/redeem")
    var post = SceneHTTP.request(url, token: configuration.writeToken)
    post.setValue(PhoneHistory.instance(for: root, using: phone), forHTTPHeaderField: PhoneHistory.header)
    post.httpBody = try JSONSerialization.data(withJSONObject: ["code": value])
    let (body, response) = try await transport.data(for: post)
    try Task.checkCancellation()
    switch response.statusCode {
    case 200: return try JSONDecoder().decode(PairedPlace.self, from: body)
    case 404, 422: throw PairingError.invalid
    default: throw PairingError.unavailable
    }
  }

  /// Remember the place's name for its card and prompt, as a matched place's is.
  static func remember(_ place: PairedPlace, in defaults: UserDefaults = .standard) {
    defaults.set(place.name, forKey: "hex.place." + place.placeId.uuidString)
  }
}
