#if os(iOS) && canImport(Network)
  import Foundation
  import Network

  /// The drone's Wi-Fi has no internet, so this never takes any other way than cellular.
  struct CellularPreview: MissionWire {
    let api: URL?
    /// A new place gets its number from the server while the spin is recorded.
    let scene: @Sendable () async throws -> UUID
    let credential: @Sendable () async throws -> String

    func send(_ method: String, path: String, body: Data, seconds: Double) async throws -> Data {
      guard let api else { throw URLError(.badURL) }
      let token = try await credential()
      let request = try PreviewHTTP.request(
        base: api, scene: try await scene(), method: method, path: path, token: token, body: body)
      guard let host = api.host else { throw URLError(.badURL) }
      let parameters = NWParameters.tls
      parameters.requiredInterfaceType = .cellular
      let connection = NWConnection(host: NWEndpoint.Host(host), port: .https, using: parameters)
      let queue = DispatchQueue(label: "hex.drone.cellular")
      connection.start(queue: queue)
      queue.asyncAfter(deadline: .now() + seconds) { [weak connection] in connection?.cancel() }
      defer { connection.cancel() }
      return try await withTaskCancellationHandler {
        try await withCheckedThrowingContinuation { (sent: CheckedContinuation<Void, Error>) in
          connection.send(
            content: request,
            completion: .contentProcessed { error in
              if let error { sent.resume(throwing: error) } else { sent.resume() }
            })
        }
        var bytes = Data()
        while bytes.count <= 262144 {
          let part: (Data, Bool) = try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: 1, maximumLength: 32768) {
              data, _, done, error in
              if let error {
                continuation.resume(throwing: error)
              } else {
                continuation.resume(returning: (data ?? Data(), done))
              }
            }
          }
          bytes.append(part.0)
          if part.1 { return try PreviewHTTP.response(bytes) }
        }
        throw URLError(.dataLengthExceedsMaximum)
      } onCancel: {
        connection.cancel()
      }
    }
  }

  /// Any connection, for planning before the phone joins the drone.
  struct OpenWire: MissionWire {
    let api: URL?
    /// A new place gets its number from the server while the spin is recorded.
    let scene: @Sendable () async throws -> UUID
    let credential: @Sendable () async throws -> String

    func send(_ method: String, path: String, body: Data, seconds: Double) async throws -> Data {
      guard let api, api.scheme == "https", let limit = PreviewHTTP.limit(method, path), body.count <= limit
      else { throw URLError(.badURL) }
      var request = URLRequest(
        url: api.appendingPathComponent("scenes/" + (try await scene()).uuidString.lowercased() + path),
        timeoutInterval: seconds)
      request.httpMethod = method
      request.httpBody = body
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.setValue("Bearer " + (try await credential()), forHTTPHeaderField: "Authorization")
      let (data, response) = try await URLSession.shared.data(for: request)
      guard let code = (response as? HTTPURLResponse)?.statusCode, (200...299).contains(code),
        data.count <= 262_144
      else { throw URLError(.badServerResponse) }
      return data
    }
  }
#endif
