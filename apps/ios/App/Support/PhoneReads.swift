import Foundation
import Globe
import Networking

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Catalog reads carry the phone's key and id: signed out, the API answers only its health
/// checks. The key goes to our own API and nowhere else, redirects included.
enum PhoneReads {
  static func request(_ url: URL, configuration: ServiceConfiguration = .init(defaults: .standard),
    phone: PhoneInstance = .shared) -> URLRequest {
    guard let root = configuration.apiRoot, sameOrigin(url, root) else { return URLRequest(url: url) }
    let token = configuration.writeToken
    var get = SceneHTTP.request(url, token: token, method: "GET")
    if !token.isEmpty {
      get.setValue(PhoneHistory.instance(for: root, using: phone), forHTTPHeaderField: PhoneHistory.header)
    }
    return get
  }

  /// A published file is a redirect to a signed storage URL, which refuses a second credential.
  static func redirect(_ next: URLRequest, from original: URL?) -> URLRequest {
    guard let url = next.url, original.map({ sameOrigin(url, $0) }) != true else { return next }
    var clean = next
    clean.setValue(nil, forHTTPHeaderField: "Authorization")
    clean.setValue(nil, forHTTPHeaderField: PhoneHistory.header)
    clean.setValue(nil, forHTTPHeaderField: "X-Organization")
    return clean
  }

  private static func sameOrigin(_ a: URL, _ b: URL) -> Bool {
    a.scheme == b.scheme && a.host == b.host && a.port == b.port
  }

  struct Transport: GlobeTransport {
    var configuration = ServiceConfiguration(defaults: .standard)
    var phone: PhoneInstance = .shared
    var inner: any APITransport = URLSessionAPITransport()
    func get(_ url: URL) async throws -> Data {
      do {
        return try await APIClient(transport: inner).data(
          for: PhoneReads.request(url, configuration: configuration, phone: phone))
      } catch APIError.httpStatus(let status) { throw GlobeError.httpStatus(status) }
    }
  }

  #if os(iOS)
    final class Redirects: NSObject, URLSessionTaskDelegate {
      func urlSession(_ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
        completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(PhoneReads.redirect(request, from: task.originalRequest?.url))
      }
    }
  #endif
}
