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
  /// The quality sheet after every Stop. Off: Stop applies the Place's chips.
  static let qualitySheet = "hex.camera.qualitySheet"

  static func enabled(_ key: String, in defaults: UserDefaults = .standard) -> Bool {
    defaults.bool(forKey: key)
  }
}

/// What Stop does with a saved scan.
enum AfterStop: Equatable {
  /// Show the quality sheet, as before.
  case ask
  /// Build with the remembered choice (the Place's chips) without asking.
  case build(ScanBuild)

  static func of(defaults: UserDefaults = .standard) -> AfterStop {
    CameraExtras.enabled(CameraExtras.qualitySheet, in: defaults)
      ? .ask : .build(ScanPreferences.build(in: defaults))
  }
}

/// `hex://pair?code=ABCDEFGH`, the laptop's pairing QR code (live-protocol v1.8).
enum PairingLink {
  static let scheme = "hex"

  static func code(from url: URL) -> String? {
    guard url.scheme?.lowercased() == scheme, url.host?.lowercased() == "pair",
      let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
      let raw = items.first(where: { $0.name == "code" })?.value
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
