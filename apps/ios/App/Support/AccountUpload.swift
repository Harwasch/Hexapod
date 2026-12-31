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
  static func clear(base: URL, cache: URL) {
    let paths = [PhoneHistoryCache.url(in: base), base.appendingPathComponent("PlaceMaps"),
      base.appendingPathComponent("Exports"), cache.appendingPathComponent(ScanPreviewGeometry.folder)]
    for path in paths { try? FileManager.default.removeItem(at: path) }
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
      request.setValue(session?.profile?.organization.id.uuidString.lowercased(),
        forHTTPHeaderField: "X-Organization")
    }
    if let book = UploadRetryBook.load(directory), book.serverDelay == true,
      let until = book.nextAttempt, until > Date() {
      throw UploadOutage(seconds: nil, database: book.unavailable == true)
    }
    let (data, response) = try await inner.data(for: request)
    guard response.statusCode == 503 else { return (data, response) }
    struct Problem: Decodable { let code: String }
    let problem = try? JSONDecoder().decode(Problem.self, from: data)
    let outage = UploadOutage(seconds: response.value(forHTTPHeaderField: "Retry-After").flatMap(Int.init),
      database: problem?.code == "database_unavailable")
    let now = Date()
    var book = UploadRetryBook.current(directory, now: now)
    book.failed(outage, now: now)
    book.save(directory)
    throw outage
  }
}
