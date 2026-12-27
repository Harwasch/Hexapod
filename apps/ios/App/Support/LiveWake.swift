import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Pre-wake on foreground (cost cap). The room and the scene services stop when idle, so
/// the app asks the API to start them as it comes to the foreground: by the time Scan is
/// pressed they are normally up, and if not, the room join retries (RoomStartRetry) while
/// they start. Fire and forget: a failed wake changes nothing on the phone.
actor LiveWake {
  struct State: Decodable, Equatable, Sendable {
    let room: String
    let services: String
  }

  static let shared = LiveWake()
  /// A foreground within this long of the last wake asks nothing: the server's answer
  /// is shared for seconds and its idle window is minutes.
  static let interval: Duration = .seconds(30)

  private var last: ContinuousClock.Instant?

  static func request(configuration: ServiceConfiguration) -> URLRequest? {
    guard let root = configuration.sceneRoot, !configuration.writeToken.isEmpty else { return nil }
    var post = SceneHTTP.request(
      root.deletingLastPathComponent().appendingPathComponent("live/wake"), token: configuration.writeToken)
    post.timeoutInterval = 10
    return post
  }

  @discardableResult
  func foreground(configuration: ServiceConfiguration, now: ContinuousClock.Instant = .now,
    transport: any APITransport = URLSessionAPITransport()) async -> State? {
    if let last, now - last < Self.interval { return nil }
    guard let request = Self.request(configuration: configuration) else { return nil }
    last = now
    do {
      let (data, response) = try await transport.data(for: request)
      guard response.statusCode == 200 else { return nil }
      return try JSONDecoder().decode(State.self, from: data)
    } catch {
      return nil
    }
  }
}
