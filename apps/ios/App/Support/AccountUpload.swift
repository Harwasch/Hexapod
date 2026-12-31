import Foundation
import Networking
import Upload
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

extension LocalCapture {
  func belongs(to root: URL) -> Bool {
    directory.deletingLastPathComponent().standardizedFileURL.path == root.standardizedFileURL.path
  }
}

enum AccountCache {
  static func clearPlaces(in defaults: UserDefaults = .standard) {
    let fixed = ["hex.currentSite.id", "hex.currentSite.name", "hex.latestScan", "hex.lastScanFailure"]
    for key in defaults.dictionaryRepresentation().keys where fixed.contains(key) || key.hasPrefix("hex.place.") {
      defaults.removeObject(forKey: key)
    }
  }

  static func clear(base: URL, cache: URL) {
    let fm = FileManager.default
    let person = base.deletingLastPathComponent()
    var roots = [base]
    if UUID(uuidString: person.lastPathComponent) != nil,
      let teams = try? fm.contentsOfDirectory(at: person, includingPropertiesForKeys: [.isSymbolicLinkKey]) {
      roots += teams.filter { url in
        UUID(uuidString: url.lastPathComponent) != nil &&
          (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false
      }
    }
    for base in roots {
      let paths = [PhoneHistoryCache.url(in: base), base.appendingPathComponent("PlaceMaps"),
        base.appendingPathComponent("Exports")]
      for path in paths { try? fm.removeItem(at: path) }
      let captures = base.appendingPathComponent("Captures")
      for directory in (try? fm.contentsOfDirectory(at: captures, includingPropertiesForKeys: nil)) ?? [] {
        StoredScans.clearViews(LocalCapture(directory: directory, upload: nil), now: .distantFuture)
      }
    }
    try? fm.removeItem(at: cache.appendingPathComponent(ScanPreviewGeometry.folder))
  }
}

struct UploadOutage: Error {
  let seconds: Int?
  let database: Bool
}

/// This transport sits below the uploader's immediate retries, including delegate wakes.
/// Record the server's deadline before control returns to the queue.
struct AccountUploadTransport: APITransport {
  let inner: any APITransport
  let directory: URL
  var binding: String?
  var keeper = AccountKeeper.shared

  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    var request = request
    if let binding {
      let session = keeper.session
      guard binding == (session?.scope ?? "Guest") else { throw UploadError.missingCredentials }
      let token = session?.usableToken ?? APICredentials.deviceToken
      guard !token.isEmpty, request.value(forHTTPHeaderField: "Authorization") == "Bearer " + token,
        session?.allowsRecording != false else { throw UploadError.missingCredentials }
      if request.value(forHTTPHeaderField: "X-Hex-Refine") != nil,
        session?.allowsProvider == false { throw UploadError.missingCredentials }
      if session == nil {
        do { try GuestConsent.shared.apply(to: &request) }
        catch { throw UploadError.missingCredentials }
      }
      request.setValue(session?.profile?.organization.id.uuidString.lowercased(),
        forHTTPHeaderField: "X-Organization")
    }
    if let book = UploadRetryBook.load(directory), book.serverDelay == true,
      let until = book.nextAttempt, until > Date() {
      throw UploadOutage(seconds: Int(ceil(until.timeIntervalSinceNow)), database: book.unavailable == true)
    }
    let (data, response) = try await inner.data(for: request)
    if binding == "Guest", response.statusCode == 403, !GuestConsent.shared.disabled {
      throw UploadError.missingCredentials
    }
    guard response.statusCode == 503 else { return (data, response) }
    struct Problem: Decodable { let code: String }
    let problem = try? JSONDecoder().decode(Problem.self, from: data)
    let delay = response.value(forHTTPHeaderField: "Retry-After").map { value in
      Int(value.trimmingCharacters(in: .whitespaces)) ?? Int(UploadRetryBook.base)
    }
    let outage = UploadOutage(seconds: delay,
      database: problem?.code == "database_unavailable")
    guard outage.database || outage.seconds != nil else { return (data, response) }
    let now = Date()
    var book = UploadRetryBook.current(directory, now: now)
    book.failed(outage, now: now)
    book.save(directory)
    throw outage
  }
}
