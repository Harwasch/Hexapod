import Foundation
import LiveLink
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

enum SceneHTTP {
  // The SDK can report an opaque signaling error immediately while a cold room boots.
  // Allow a minute from the first such failure. Stop still cancels the publisher task.
  static let roomRetry = RoomStartRetry(unknownWindow: .seconds(60))

  /// Match requests copy this request, so they carry the same phone id.
  static func admission(root: URL, target: UUID?, token: String,
    phone: PhoneInstance = .shared) -> URLRequest {
    let base = target == nil ? root : root.deletingLastPathComponent().appendingPathComponent("places")
    var post = request(base.appendingPathComponent("phone"), token: token)
    post.setValue(PhoneHistory.instance(for: root, using: phone), forHTTPHeaderField: PhoneHistory.header)
    return post
  }

  static func request(_ url: URL, token: String, method: String = "POST") -> URLRequest {
    var request = URLRequest(url: url)
    request.httpMethod = method
    request.timeoutInterval = 90
    if !token.isEmpty { request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization") }
    if method == "POST" { request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
    return request
  }

  // RoomStartRetry owns re-admission, including fresh grants after reconnects.
  static func grant(_ request: URLRequest, expected: Int,
    transport: any APITransport = URLSessionAPITransport()) async throws -> Data {
    let (body, response) = try await transport.data(for: request)
    guard response.statusCode == expected else { throw RoomResponseError(status: response.statusCode) }
    return body
  }
}

struct SceneDecision: Decodable, Sendable {
  let id: UUID
  let name: String?
  let quality: ScanQuality?
  let keepImproving: Bool
}

extension SceneHTTP {
  static func finishRoom(_ directory: URL, configuration: ServiceConfiguration, fast: Bool = false,
    transport: any APITransport = URLSessionAPITransport(),
    sleep: @escaping @Sendable (Duration) async throws -> Void = { try await Task.sleep(for: $0) }) async {
    let client = APIClient(transport: transport, sleep: sleep)
    for attempt in 0...6 {
      do {
        let decision = try await stop(directory.lastPathComponent, configuration: configuration, client: client)
        guard FileManager.default.fileExists(atPath: directory.appendingPathComponent("manifest.json").path) else { return }
        let name = decision.name == "iPhone scan" ? nil : decision.name
        do { try ScanVisit(sceneID: decision.id, name: name, quality: decision.quality).save(directory) }
        catch { SessionJournal.note(.error(stage: "place", code: ModelDiagnostics.reason(error)), in: directory) }
        if fast && decision.quality == nil {
          do {
            _ = try await build(ScanBuild(), scanID: directory.lastPathComponent, sceneID: decision.id,
              configuration: configuration, transport: transport)
          } catch { SessionJournal.note(.error(stage: "fastBuild", code: ModelDiagnostics.reason(error)), in: directory) }
        }
        return
      } catch APIError.httpStatus(404) where attempt < 6 {
        // A short scan can finish before the admission transaction commits.
        do { try await sleep(RetryPolicy.delay(attempt: attempt)) } catch { return }
      } catch {
        SessionJournal.note(.error(stage: "roomStop", code: ModelDiagnostics.reason(error)), in: directory)
        return
      }
    }
  }

  static func stop(_ scanID: String, configuration: ServiceConfiguration,
    client: APIClient = APIClient()) async throws -> SceneDecision {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    var post = request(root.appendingPathComponent("phone/" + scanID + "/stop"), token: configuration.writeToken)
    post.setValue(PhoneHistory.instance(for: root), forHTTPHeaderField: PhoneHistory.header)
    let data = try await client.data(for: post)
    return try JSONDecoder().decode(SceneDecision.self, from: data)
  }

  static func build(_ choice: ScanBuild, scanID: String, sceneID: UUID,
    configuration: ServiceConfiguration, transport: any APITransport = URLSessionAPITransport()) async throws -> SceneDecision {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    var post = request(root.appendingPathComponent(sceneID.uuidString + "/build"), token: configuration.writeToken)
    post.setValue(PhoneHistory.instance(for: root), forHTTPHeaderField: PhoneHistory.header)
    post.httpBody = try JSONSerialization.data(withJSONObject: [
      "scanId": scanID, "quality": choice.quality.rawValue, "keepImproving": choice.keepImproving,
    ])
    // A paid submission is never automatically repeated.
    let data = try await grant(post, expected: 200, transport: transport)
    return try JSONDecoder().decode(SceneDecision.self, from: data)
  }

  static func active(configuration: ServiceConfiguration) async throws -> Set<UUID> {
    guard let root = configuration.sceneRoot else { throw URLError(.badURL) }
    let get = request(root.appendingPathComponent("active"), token: configuration.writeToken, method: "GET")
    return try JSONDecoder().decode(Set<UUID>.self, from: try await APIClient().data(for: get))
  }
}

/// Where a quality choice goes. Fast without cloud improvement is accepted locally
/// first and never waits for Stop or a grant; the room is reconciled afterwards.
enum QualityRoute: Equatable {
  case fixture, local(reconcile: Bool), cloud

  static func of(_ build: ScanBuild, fixture: Bool, simulated: Bool, uiTest: Bool) -> QualityRoute {
    if fixture { return .fixture }
    if build == ScanBuild() { return .local(reconcile: !simulated && !uiTest) }
    return .cloud
  }
}
