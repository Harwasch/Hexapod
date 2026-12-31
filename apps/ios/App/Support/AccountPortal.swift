import Foundation
import Networking
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

enum PhoneRole: String, Codable, CaseIterable {
  case owner, admin, editor, viewer
}

struct PhoneOrganization: Codable, Identifiable, Equatable {
  let id: UUID
  let name: String
  let role: PhoneRole
  let suspended: Bool
  let plan: String
  var purgeAfter: String?
  var managesPeople: Bool { role == .owner || role == .admin }
  var canScan: Bool { !suspended && role != .viewer }
  func canInvite(_ invited: PhoneRole) -> Bool {
    managesPeople && !suspended && (invited != .owner || role == .owner)
  }
}

struct PhoneProfile: Codable, Equatable {
  let id: UUID
  let name: String
  let homeOrganizationId: UUID
  let organization: PhoneOrganization
}

struct PhoneMember: Decodable, Identifiable {
  let id: UUID
  let name: String
  let email: String?
  let role: PhoneRole
}

struct PhoneDocument: Codable, Equatable {
  let document, version, path: String
  func url(_ web: URL?) -> URL? {
    guard ["Terms", "Privacy"].contains(document), path == "/" + document.lowercased(),
      web?.scheme == "https" else { return nil }
    return web?.appendingPathComponent(document.lowercased())
  }
}

struct PendingPrivacy: Codable, Equatable {
  let terms: [PhoneDocument]
  let deletionAt: String?
  var blocked: Bool { deletionAt != nil || !terms.isEmpty }
}

enum ConsentKind: String, CaseIterable { case recording, provider, openai, drawProvider }

struct PhonePrivacy: Codable, Equatable {
  struct Provider: Codable, Equatable { let name: String; let enabled: Bool }
  struct Impact: Codable, Equatable { let eraseAt: String; let items: [String] }
  struct Export: Codable, Equatable { let state: String; let parts: [UUID]; let expiresAt: String? }
  var versions: [String: String]?
  let recording: Bool
  let provider, openai, drawProvider: Provider?
  let deletion: Impact?
  let export: Export?

  func choice(_ kind: ConsentKind) -> Provider? {
    switch kind {
    case .recording: .init(name: "Recording", enabled: recording)
    case .provider: provider
    case .openai: openai
    case .drawProvider: drawProvider
    }
  }
}

struct PhoneBilling: Decodable { let status: String }

struct ExitTeam: Decodable, Identifiable {
  struct Member: Decodable { let personId: UUID; let name: String; let email: String? }
  enum Choice: Hashable { case transfer(UUID), delete }
  let organizationId: UUID
  let name: String
  let members: [Member]
  var id: UUID { organizationId }

  static func decisions(_ teams: [Self], _ choices: [UUID: Choice]) throws -> [[String: String]] {
    try teams.map { team in
      var row = ["organizationId": team.id.uuidString]
      switch choices[team.id] {
      case .transfer(let person) where team.members.contains(where: { $0.personId == person }):
        row["action"] = "transfer"
        row["personId"] = person.uuidString
      case .delete: row["action"] = "delete"
      default: throw AccountError.unavailable
      }
      return row
    }
  }
}

/// One immutable bearer and organization per operation, including multi-step reads.
struct AccountPortal: Sendable {
  let api: URL
  let jwt: String
  let organization: UUID?
  let transport: any APITransport

  func request(_ path: String, method: String = "GET") -> URLRequest {
    var request = SceneHTTP.request(api.appendingPathComponent(path), token: jwt, method: method)
    request.cachePolicy = .reloadIgnoringLocalCacheData
    request.httpShouldHandleCookies = false
    let personal = ["privacy/pending", "privacy/cancel", "privacy/agree"].contains(path)
    request.setValue(personal ? nil : organization?.uuidString.lowercased(), forHTTPHeaderField: "X-Organization")
    return request
  }

  private func read<T: Decodable>(_ path: String) async throws -> T {
    let (data, response) = try await transport.data(for: request(path))
    guard response.statusCode == 200 else { throw AccountError.refused(response.statusCode) }
    return try JSONDecoder().decode(T.self, from: data)
  }

  /// The API mounts these routes only when their respective switches are enabled.
  private func feature<T: Decodable>(_ path: String) async throws -> T? {
    do { return try await read(path) as T }
    catch AccountError.refused(404) { return nil }
  }

  func pending() async throws -> PendingPrivacy? { try await feature("privacy/pending") }
  func profile() async throws -> PhoneProfile? { try await feature("people/me") }
  func billing() async throws -> PhoneBilling? { try await feature("billing") }
  func privacy() async throws -> PhonePrivacy { try await read("privacy") }
  func organizations() async throws -> [PhoneOrganization] { try await read("organizations") }
  func members() async throws -> [PhoneMember] { try await read("memberships") }

  private func write(_ path: String, _ body: [String: Any], method: String = "POST") async throws {
    var request = request(path, method: method)
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = try JSONSerialization.data(withJSONObject: body)
    let (_, response) = try await transport.data(for: request)
    guard (200...299).contains(response.statusCode) else { throw AccountError.refused(response.statusCode) }
  }

  func rename(_ name: String) async throws { try await write("people/me", ["name": name], method: "PATCH") }
  func invite(_ email: String, role: PhoneRole, team: PhoneOrganization) async throws {
    guard team.id == organization, team.canInvite(role) else { throw AccountError.unavailable }
    try await write("invites", ["email": email, "role": role.rawValue])
  }
  func choose(_ kind: ConsentKind, enabled: Bool, version: String? = nil) async throws {
    var body: [String: Any] = ["type": kind.rawValue, "enabled": enabled, "surface": "phone"]
    body["version"] = version
    try await write("privacy", body)
  }
  func agree(_ terms: [PhoneDocument]) async throws {
    try await write("privacy/agree", ["surface": "phone", "terms": terms.map {
      ["document": $0.document, "version": $0.version]
    }])
  }
  func cancel() async throws { try await write("privacy/cancel", [:]) }
  func export() async throws { try await write("privacy", ["type": "export"]) }

  func delete(_ teams: [[String: String]], rights: Bool, reportFreshness: Bool = true) async throws -> [ExitTeam] {
    var request = request(rights ? "privacy" : "me", method: rights ? "POST" : "DELETE")
    if rights || !teams.isEmpty {
      var body: [String: Any] = ["teams": teams]
      if rights { body["type"] = "delete" }
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.httpBody = try JSONSerialization.data(withJSONObject: body)
    }
    let (data, response) = try await transport.data(for: request)
    if (200...299).contains(response.statusCode) { return [] }
    struct Problem: Decodable { let code: String; let teams: [ExitTeam]? }
    if let problem = try? JSONDecoder().decode(Problem.self, from: data) {
      switch problem.code {
      case "delete_on_web": throw AccountError.web
      case "fresh_sign_in": throw AccountError.fresh
      case "ownership_required" where response.statusCode == 409:
        if let teams = problem.teams, !teams.isEmpty { return teams }
      default: break
      }
    } else if response.statusCode == 403, reportFreshness {
      throw AccountError.fresh
    }
    throw AccountError.refused(response.statusCode)
  }
}

extension AccountPortal {
  func download(_ part: UUID, job: PhonePrivacy.Export) throws -> URLRequest {
    guard job.state == "Ready", job.parts.contains(part) else { throw AccountError.unavailable }
    return request("privacy/export/" + part.uuidString)
  }
}
