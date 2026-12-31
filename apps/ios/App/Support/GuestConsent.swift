import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Keep the published version in memory. Only the guest's own decision survives restart.
final class GuestConsent: @unchecked Sendable {
  static let shared = GuestConsent()
  private let lock = NSLock()
  private let defaults: UserDefaults
  private let key = "hex.consent.guestRecording"
  private var published: String?
  private var absent = false
  private var latest = UUID()

  init(defaults: UserDefaults = .standard) { self.defaults = defaults }
  var version: String? { lock.withLock { published } }
  var disabled: Bool { lock.withLock { absent } }
  var accepted: Bool {
    lock.withLock { published != nil && defaults.string(forKey: key) == published }
  }

  func refresh(api: URL, transport: any APITransport) async throws {
    struct Answer: Decodable { let dataExport: Bool; let versions: [String: String] }
    let attempt = UUID()
    guard lock.withLock({ latest = attempt; return !absent }) else { return }
    var request = URLRequest(url: api.appendingPathComponent("privacy/capabilities"),
      cachePolicy: .reloadIgnoringLocalCacheData)
    request.httpShouldHandleCookies = false
    request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
    let (data, response) = try await transport.data(for: request)
    var value: String?
    if response.statusCode != 404 {
      guard response.statusCode == 200 else { throw AccountError.unavailable }
      let answer = try JSONDecoder().decode(Answer.self, from: data)
      if answer.dataExport {
        guard let version = answer.versions["recording"], !version.isEmpty, version.count <= 64,
          !version.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        else { throw AccountError.unavailable }
        value = version
      }
    }
    lock.withLock {
      guard latest == attempt else { return }
      published = value
      absent = value == nil
    }
  }

  func accept(_ displayed: String) {
    lock.withLock {
      if displayed == published { defaults.set(displayed, forKey: key) }
    }
  }

  func apply(to request: inout URLRequest) throws {
    try lock.withLock {
      guard let published else { return }
      guard defaults.string(forKey: key) == published else { throw AccountError.unavailable }
      request.setValue(published, forHTTPHeaderField: "X-Recording-Consent")
    }
  }
}
