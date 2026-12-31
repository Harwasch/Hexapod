import Cloud
import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Recheck on every connection, including retries made by an existing answerer.
struct ProviderAccess: SSETransport {
  let keeper: AccountKeeper
  let scope: String
  let api: URL
  var transport: any APITransport = NeonAuth.CookielessTransport()

  var guest: GuestConsent = .shared

  func authorize(_ request: URLRequest) async throws -> URLRequest {
    var request = request
    let current = keeper.session
    guard scope == (current?.scope ?? "Guest") else { throw AccountError.unavailable }
    // Guests have no personal decision. If rights are enabled they must sign in
    // before a question can leave the phone. The discovery GET carries no prompt.
    if current?.pending == nil && !guest.disabled {
      guard guest.version == nil else { throw AccountError.unavailable }
      let probe = URLRequest(url: api.appendingPathComponent("privacy"), cachePolicy: .reloadIgnoringLocalCacheData)
      let (_, response) = try await transport.data(for: probe)
      guard response.statusCode == 404, keeper.session == current else { throw AccountError.unavailable }
    }
    guard let session = current else { return request }
    guard session.allowsProvider,
      request.value(forHTTPHeaderField: "Authorization") == "Bearer " + session.jwt
    else { throw AccountError.unavailable }
    let organization = session.profile?.organization.id
    if session.pending != nil {
      let portal = AccountPortal(api: api, jwt: session.jwt, organization: organization, transport: transport)
      let decision = try await portal.privacy().provider
      guard decision?.enabled == true, decision?.name == session.privacy?.provider?.name,
        keeper.session == current else { throw AccountError.unavailable }
    }
    request.setValue(organization?.uuidString.lowercased(), forHTTPHeaderField: "X-Organization")
    return request
  }

  func connect(_ request: URLRequest) async throws -> SSEConnection {
    let approved = try await authorize(request)
    return try await URLSessionSSETransport().connect(approved)
  }
}
