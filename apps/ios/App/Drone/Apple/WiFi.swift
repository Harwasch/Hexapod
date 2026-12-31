#if os(iOS) && canImport(Network)
  import Foundation
  import Network

  /// A path observation controls admission only. URLSession enforces cost and interface
  /// restrictions if the hotspot changes or the phone moves during a PUT.
  final class PhoneWiFi: NSObject, UnmeteredTransport, URLSessionTaskDelegate {
    private let monitor = NWPathMonitor()
    private let base: URL
    private let credential: @Sendable () async throws -> String
    init(base: URL, credential: @escaping @Sendable () async throws -> String) {
      self.base = base
      self.credential = credential
      super.init()
      monitor.start(queue: DispatchQueue(label: "hex.drone.archive"))
    }
    deinit { monitor.cancel() }

    func wifi() async -> Bool {
      let path = monitor.currentPath
      return path.status == .satisfied && path.usesInterfaceType(.wifi) && !path.isExpensive
        && !path.isConstrained
    }

    func urlSession(
      _ session: URLSession, task: URLSessionTask,
      willPerformHTTPRedirection response: HTTPURLResponse,
      newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
      completionHandler(nil)
    }

    private func session() -> URLSession {
      let config = URLSessionConfiguration.ephemeral
      config.allowsCellularAccess = false
      config.allowsExpensiveNetworkAccess = false
      config.allowsConstrainedNetworkAccess = false
      config.waitsForConnectivity = false
      return URLSession(configuration: config, delegate: self, delegateQueue: nil)
    }

    func api(_ method: String, path: String, body: Data) async throws -> Data {
      guard base.scheme == "https", await wifi() else { throw DroneImportError.metered }
      var request = URLRequest(url: base.appendingPathComponent(path))
      request.httpMethod = method
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.setValue("Bearer " + (try await credential()), forHTTPHeaderField: "Authorization")
      let client = session()
      defer { client.finishTasksAndInvalidate() }
      let (bytes, response) = try await client.upload(for: request, from: body)
      guard (200...299).contains((response as? HTTPURLResponse)?.statusCode ?? 0) else {
        throw URLError(.badServerResponse)
      }
      return bytes
    }

    func put(_ file: URL, to url: URL) async throws -> String {
      guard url.scheme == "https", await wifi() else { throw DroneImportError.metered }
      var request = URLRequest(url: url)
      request.httpMethod = "PUT"
      let client = session()
      defer { client.finishTasksAndInvalidate() }
      let (_, response) = try await client.upload(for: request, fromFile: file)
      guard let http = response as? HTTPURLResponse, (200...299).contains(http.statusCode),
        let etag = http.value(forHTTPHeaderField: "ETag")
      else { throw URLError(.badServerResponse) }
      return etag
    }
  }
#endif
