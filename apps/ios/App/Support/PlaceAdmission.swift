import Foundation
import LiveLink
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// A candidate place for a provisional scan. `overlay` (optional) is the new scan
/// reprojected into the thumbnail's view, same size, drawn over it. `outcome` is
/// "ask" in v1.7. Strong fits resolve without a suggestion. "join" is reserved.
struct PlaceSuggestion: Decodable, Sendable, Equatable {
  let sceneId: UUID
  let thumbnail: Data
  var overlay: Data?
  var confidence: Double?
  var outcome: String?
}

/// Room grant returned by admission and match. `pose` maps scan space to place space.
struct RoomGrant: Decodable, Sendable {
  let url, token, identity: String
  let sceneId: UUID
  let pose: [Float]?
  let result: String?
  let suggestion: PlaceSuggestion?

  // Only an origin grant guarantees the admission view is already in place space.
  var canReuseOpening: Bool {
    result == "new" && (pose == nil || pose == [0, 0, 0, 0, 0, 0, 1])
  }

  // A named place can accept a video feed without a scan-to-place transform.
  var publishesGeometry: Bool { result != "unregistered" && result != "pending" }
}

enum PlaceAdmission {
  enum Next: Equatable { case publish, match, preview }

  /// Strong fits join on their own after this long unless New is tapped.
  static let autoJoinSeconds = 2.0

  /// The admission reply decides whether the scan can publish or needs a match.
  /// A targeted scan publishes only to the place it named, never a provisional room.
  static func afterAdmission(_ grant: RoomGrant, target: UUID?,
    acceptsRoom: (String) -> Bool) throws -> Next {
    guard acceptsRoom(grant.url) else { throw RoomLocalError.invalidGrant }
    if let target {
      guard grant.sceneId == target, grant.suggestion == nil
      else { throw RoomLocalError.invalidGrant }
    }
    if grant.result != "pending" { return .publish }
    // Old servers return a pending sensor credential. Never use it for local data.
    return target != nil && grant.identity.hasPrefix("preview:") ? .preview : .match
  }

  /// The grant used to connect must be resolved and point at an accepted room.
  static func publishable(_ grant: RoomGrant, target: UUID? = nil, acceptsRoom: (String) -> Bool) throws -> RoomGrant {
    guard acceptsRoom(grant.url), grant.identity.hasPrefix("sensor:"), grant.result != "pending", target == nil || target == grant.sceneId else { throw RoomLocalError.invalidGrant }
    return grant
  }

  /// How the prompt behaves. Weak or unlabelled fits always wait for Join or New.
  static func offer(_ suggestion: PlaceSuggestion, automatic: Bool, local: Data?) -> PlaceOffer {
    let strong = suggestion.outcome == "join"
    return PlaceOffer(thumbnail: suggestion.thumbnail, overlay: suggestion.overlay ?? local,
      autoJoin: automatic && strong ? autoJoinSeconds : nil)
  }

  /// POST `/scenes/phone/{scanId}/match` until the server resolves the place.
  /// A suggestion asks once; the answer is kept in `evidence.choice` so retries never re-ask.
  static func match(_ initial: URLRequest, scanID: UUID, evidence: inout PlaceRequest,
    transport: any APITransport = URLSessionAPITransport(),
    ask: (PlaceSuggestion) async -> Bool) async throws -> RoomGrant {
    var request = initial
    request.url = initial.url?.appendingPathComponent(scanID.uuidString + "/match")
    for _ in 0..<2 {
      try Task.checkCancellation()
      request.httpBody = try JSONEncoder().encode(evidence)
      let body = try await SceneHTTP.grant(request, expected: 200, transport: transport)
      let reply = try JSONDecoder().decode(RoomGrant.self, from: body)
      guard let suggestion = reply.suggestion else { return reply }
      try Task.checkCancellation()
      await evidence.decide(sceneID: suggestion.sceneId) { await ask(suggestion) }
    }
    throw URLError(.cannotParseResponse)
  }
}
