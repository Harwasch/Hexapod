import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif
#if canImport(Security)
  import Security
#endif

/// The bundled phone credential is shared. Keep a separate opaque receipt per API origin.
enum PhoneHistory {
  static let header = "X-Hex-Phone-Instance"
  private static let lock = NSLock()
  static func instance(for url: URL) -> String? {
    #if canImport(Security)
      guard url.scheme == "https", let host = url.host, !LaunchMode.current.isUITest else { return nil }
      return lock.withLock {
        let key: [CFString: Any] = [
          kSecClass: kSecClassGenericPassword, kSecAttrService: "hex.phone.history",
          kSecAttrAccount: host + "-" + String(url.port ?? 443),
        ]
        var result: CFTypeRef?
        let query = key.merging([kSecReturnData: true]) { _, value in value }
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecSuccess, let data = result as? Data { return String(data: data, encoding: .utf8) }
        guard status == errSecItemNotFound else { return nil }
        let id = UUID().uuidString
        var item = key
        item[kSecValueData] = Data(id.utf8)
        item[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess ? id : nil
      }
    #else
      return nil
    #endif
  }

  struct UploadTransport: APITransport {
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
      var request = request
      if let url = request.url, request.httpMethod == "PUT",
        url.deletingLastPathComponent().lastPathComponent == "bundles" {
        request.setValue(instance(for: url), forHTTPHeaderField: header)
      }
      return try await URLSessionAPITransport().data(for: request)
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
    repeat {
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

struct PhoneScan: Decodable, Sendable {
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
