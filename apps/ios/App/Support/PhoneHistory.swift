import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif
#if canImport(Security)
  import Security
#endif

/// Where the per-install phone id lives. The app uses the Keychain; tests use memory.
protocol PhoneInstanceStore: Sendable {
  func read(_ account: String) -> String?
  func write(_ value: String, for account: String) -> Bool
}

/// One random UUID per install and API origin, never synced or restored to another
/// device. Sent on admission, match, bundle upload, history and the upload diff, so
/// one iPhone is one sensor. If the Keychain refuses, the id still holds for this run.
final class PhoneInstance: @unchecked Sendable {
  static let shared = PhoneInstance(store: KeychainInstanceStore())
  private let store: any PhoneInstanceStore
  private let lock = NSLock()
  private var cache: [String: String] = [:]
  init(store: any PhoneInstanceStore) { self.store = store }

  static func account(for url: URL) -> String? {
    guard let host = url.host else { return nil }
    #if DEBUG
      if url.scheme == "http", ["localhost", "127.0.0.1", "::1"].contains(host) { return host + "-" + String(url.port ?? 80) }
    #endif
    guard url.scheme == "https" else { return nil }
    return host + "-" + String(url.port ?? 443)
  }

  /// Do not bind a bundle until a relaunch can recover the same installation.
  func durableID(for url: URL) -> String? {
    guard let account = Self.account(for: url), let original = id(for: url) else { return nil }
    return lock.withLock {
      if store.read(account) == nil { _ = store.write(original, for: account) }
      guard let saved = store.read(account), UUID(uuidString: saved)?.uuidString == original else { return nil }
      return original
    }
  }

  func id(for url: URL) -> String? {
    guard let account = Self.account(for: url) else { return nil }
    return lock.withLock {
      if let known = cache[account] { return known }
      let id = store.read(account).flatMap { UUID(uuidString: $0)?.uuidString } ?? {
        let fresh = UUID().uuidString
        if !store.write(fresh, for: account) { NSLog("Phone id kept in memory only") }
        return fresh
      }()
      cache[account] = id
      return id
    }
  }
}

struct KeychainInstanceStore: PhoneInstanceStore {
  func read(_ account: String) -> String? {
    #if canImport(Security)
      var result: CFTypeRef?
      let query: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword, kSecAttrService: "hex.phone.history",
        kSecAttrAccount: account, kSecReturnData: true,
      ]
      guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
        let data = result as? Data else { return nil }
      return String(data: data, encoding: .utf8)
    #else
      return nil
    #endif
  }
  func write(_ value: String, for account: String) -> Bool {
    #if canImport(Security)
      let item: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword, kSecAttrService: "hex.phone.history",
        kSecAttrAccount: account, kSecValueData: Data(value.utf8),
        kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
      ]
      return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    #else
      return false
    #endif
  }
}

/// The bundled phone credential is shared. Keep a separate opaque receipt per API origin.
enum PhoneHistory {
  static let header = "X-Hex-Phone-Instance"
  static func instance(for url: URL, using phone: PhoneInstance = .shared) -> String? {
    guard !LaunchMode.current.isUITest else { return nil }
    return phone.id(for: url)
  }

  /// Adds the phone id to every authenticated bundle control request (begin,
  /// register, parts, complete, process, status). The API refuses those from
  /// any other installation once the bundle is bound. Signed storage part
  /// uploads carry no bearer and never get the id.
  struct UploadTransport: APITransport {
    var inner: any APITransport = URLSessionAPITransport()
    var phone: PhoneInstance = .shared
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
      var request = request
      if let url = request.url, url.pathComponents.contains("captures"),
        request.value(forHTTPHeaderField: "Authorization")?.hasPrefix("Bearer ") == true {
        guard let device = phone.durableID(for: url) else { throw URLError(.cannotWriteToFile) }
        request.setValue(device, forHTTPHeaderField: header)
      }
      return try await inner.data(for: request)
    }
  }

  private struct Query: Encodable {
    let scanIds, captureIds: [UUID]
    let cursor: String?
  }
  private struct Page: Decodable {
    let scans: [PhoneScan]
    let nextCursor: String?
  }

  static let maximumPages = 50

  static func fetch(configuration: ServiceConfiguration, local: [CaptureRow],
    client: APIClient = APIClient(), instanceID: String? = nil) async throws -> [PhoneScan] {
    guard let root = configuration.sceneRoot, !configuration.writeToken.isEmpty,
      let receipt = instanceID ?? instance(for: root) else { throw URLError(.userAuthenticationRequired) }
    let url = root.deletingLastPathComponent().appendingPathComponent("places/phone/history")
    var request = SceneHTTP.request(url, token: configuration.writeToken)
    request.setValue(receipt, forHTTPHeaderField: header)
    request.cachePolicy = .reloadIgnoringLocalCacheData
    let rows = local.filter { $0.manifest?.simulated != true }
    let ids = Set(rows.compactMap { UUID(uuidString: $0.local.id) } + rows.compactMap { $0.local.upload?.bundleID })
    let captures = rows.compactMap { $0.local.upload?.captureID.flatMap(UUID.init(uuidString:)) }
    let decoder = JSONDecoder()
    decoder.dateDecodingStrategy = .custom { decoder in
      let value = try decoder.singleValueContainer().decode(String.self)
      let fractional = ISO8601DateFormatter()
      fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
      guard let date = fractional.date(from: value) ?? ISO8601DateFormatter().date(from: value)
      else { throw URLError(.cannotParseResponse) }
      return date
    }
    var seen = Set<String>(), scans = [PhoneScan]()
    var cursor: String?
    var pages = 0
    repeat {
      pages += 1
      guard pages <= maximumPages else { break }
      request.httpBody = try JSONEncoder().encode(Query(scanIds: ids.sorted { $0.uuidString < $1.uuidString },
        captureIds: captures, cursor: cursor))
      let page = try decoder.decode(Page.self, from: try await client.data(for: request))
      guard page.scans.allSatisfy({ $0.scanId != nil || $0.captureId != nil }) else {
        throw URLError(.cannotParseResponse)
      }
      scans += page.scans
      cursor = page.nextCursor
      if let cursor, !seen.insert(cursor).inserted { throw URLError(.cannotParseResponse) }
    } while cursor != nil
    return scans
  }
}

/// The last device history the server returned, so past visits still show at a
/// cold launch or offline. Read-only evidence: it never creates files or jobs.
struct PhoneHistoryCache: Codable, Sendable {
  let origin: String
  let scans: [PhoneScan]

  static func url(in base: URL) -> URL { base.appendingPathComponent("PhoneHistory.json") }

  static func load(in base: URL, for configuration: ServiceConfiguration) -> [PhoneScan] {
    guard let origin = configuration.sceneRoot?.absoluteString,
      let data = try? ScanMetadata.read(url(in: base), limit: 8 << 20),
      let cache = try? JSONDecoder().decode(Self.self, from: data), cache.origin == origin
    else { return [] }
    return cache.scans
  }

  static func save(_ scans: [PhoneScan], in base: URL, for configuration: ServiceConfiguration) {
    guard let origin = configuration.sceneRoot?.absoluteString else { return }
    do {
      try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
      try JSONEncoder().encode(Self(origin: origin, scans: scans)).write(to: url(in: base), options: .atomic)
    } catch { NSLog("Phone history not cached") }
  }
}

struct PhoneScan: Codable, Sendable {
  var scanId, captureId, placeId: UUID?
  var name: String?
  let startedAt: Date
  var simulated: Bool?
  var id: String { "server/" + ((scanId ?? captureId)?.uuidString ?? "") }
}

struct ScanTarget: Sendable {
  let sceneID: UUID?
  let name: String
  let details: CaptureDetails?
  let model: Bool
}

enum PlaceEntry: Identifiable, Sendable {
  case local(CaptureRow), server(PhoneScan)
  var id: String {
    switch self {
    case .local(let row): row.id
    case .server(let scan): scan.id
    }
  }
  var date: Date {
    switch self {
    case .local(let row): row.date
    case .server(let scan): scan.startedAt
    }
  }
}
