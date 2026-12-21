import Foundation
import LiveLink
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// A candidate place for a provisional scan. `overlay` (optional) is the new scan
/// reprojected into the thumbnail's view, same size, drawn over it. `outcome` is
/// "ask" for a weak fit and "join" for a strong one; older servers send neither.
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
}

enum PlaceAdmission {
  enum Next: Equatable { case publish, match }

  /// Strong fits join on their own after this long unless New is tapped.
  static let autoJoinSeconds = 2.0

  /// The admission reply decides whether the scan can publish or needs a match.
  /// A targeted scan publishes only to the place it named, never a provisional room.
  static func afterAdmission(_ grant: RoomGrant, target: UUID?,
    acceptsRoom: (String) -> Bool) throws -> Next {
    guard acceptsRoom(grant.url) else { throw RoomLocalError.invalidGrant }
    if let target {
      guard grant.sceneId == target, grant.result != "pending", grant.suggestion == nil
      else { throw RoomLocalError.invalidGrant }
      return .publish
    }
    return grant.result == "pending" ? .match : .publish
  }

  /// The grant used to connect must be resolved and point at an accepted room.
  static func publishable(_ grant: RoomGrant, acceptsRoom: (String) -> Bool) throws -> RoomGrant {
    guard acceptsRoom(grant.url), grant.result != "pending" else { throw RoomLocalError.invalidGrant }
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
