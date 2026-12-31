import Foundation
import Networking
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

actor PhoneServer: APITransport {
  var requests = [URLRequest]()
  var answers: [(Int, String)]
  private var stop: (String, String, Int)?
  private var paused = false
  func pause(_ path: String, method: String, after: Int) { stop = (path, method, after) }
  private var finished = false
  func done() { finished = true }
  func waitForPause() async throws {
    while !paused && !finished { await Task.yield() }
    try #require(paused)
  }
  func release() { paused = false; stop = nil }
  init(_ answers: [(Int, String)] = []) { self.answers = answers }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    requests.append(request)
    guard !answers.isEmpty else { throw URLError(.notConnectedToInternet) }
    let (status, body) = answers.removeFirst()
    if let stop, request.url?.lastPathComponent == stop.0, request.httpMethod == stop.1,
      requests.count > stop.2 {
      paused = true
      while paused { await Task.yield() }
    }
    var headers = ["Set-Cookie": "teloverse.two_factor=fixture; Path=/; Secure"]
    if request.url?.path == "/old/get-session",
      let json = try JSONSerialization.jsonObject(with: Data(body.utf8)) as? [String: Any],
      let fields = json["session"] as? [String: String] {
      headers["set-auth-jwt"] = fields["token"]
    }
    return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status,
      httpVersion: nil, headerFields: headers)!)
  }
}

struct AccountPortalTests {
  let root = URL(string: "https://example.com/api/v1")!
  let user = UUID(), org = UUID()
  func client(_ server: PhoneServer) -> AccountPortal {
    AccountPortal(api: root, jwt: "fixture", organization: org, transport: server)
  }

  @Test func missingRoutesAreOffButOutagesAreNot() async throws {
    let server = PhoneServer([(404, ""), (404, ""), (404, ""), (503, ""), (403, "")])
    let api = client(server)
    #expect(try await api.pending() == nil)
    #expect(try await api.profile() == nil)
    #expect(try await api.billing() == nil)
    await #expect(throws: AccountError.refused(503)) { try await api.pending() }
    await #expect(throws: AccountError.refused(403)) { try await api.profile() }
    let requests = await server.requests
    #expect(requests[0].value(forHTTPHeaderField: "X-Organization") == nil)
    #expect(requests[1].value(forHTTPHeaderField: "X-Organization") == org.uuidString.lowercased())
    #expect(requests.allSatisfy { $0.value(forHTTPHeaderField: "Authorization") == "Bearer fixture" })
  }

  @Test func rolesAndSuspension() {
    for role in PhoneRole.allCases {
      for suspended in [true, false] {
        let team = PhoneOrganization(id: org, name: "Example", role: role, suspended: suspended, plan: "Test")
        #expect(team.managesPeople == [.owner, .admin].contains(role))
        #expect(team.canScan == (!suspended && role != .viewer))
        for offered in PhoneRole.allCases {
          #expect(team.canInvite(offered) == (!suspended &&
            (role == .owner || (role == .admin && offered != .owner))))
        }
      }
    }
  }

  @Test func agreementAndChoices() async throws {
    let server = PhoneServer([(204, ""), (204, ""), (204, ""), (204, ""), (204, "")])
    let api = client(server)
    try await api.agree([.init(document: "Terms", version: "2", path: "/terms")])
    for key in ConsentKind.allCases { try await api.choose(key, enabled: key == .recording) }
    let calls = await server.requests
    #expect(calls.count == 5)
    for (index, call) in calls.enumerated() {
      let json = try #require(JSONSerialization.jsonObject(with: call.httpBody!) as? [String: Any])
      #expect(json["surface"] as? String == "phone")
      if index == 0 {
        #expect(json["terms"] as? [[String: String]] == [["document": "Terms", "version": "2"]])
      } else {
        let kind = ConsentKind.allCases[index - 1]
        #expect(json["type"] as? String == kind.rawValue)
        #expect(json["enabled"] as? Bool == (kind == .recording))
      }
    }
    #expect(PhoneDocument(document: "Terms", version: "2", path: "//example.com").url(root) == nil)
  }

  @Test func ownerMustChooseEachTeam() throws {
    let other = UUID()
    let teams = [
      ExitTeam(organizationId: org, name: "A", members: [.init(personId: user, name: "A", email: nil)]),
      ExitTeam(organizationId: other, name: "B", members: []),
    ]
    #expect(throws: AccountError.unavailable) { try ExitTeam.decisions(teams, [org: .transfer(user)]) }
    #expect(throws: AccountError.unavailable) {
      try ExitTeam.decisions(teams, [org: .delete, other: .transfer(user)])
    }
    let choices = try ExitTeam.decisions(teams, [org: .transfer(user), other: .delete])
    #expect(choices == [
      ["action": "transfer", "organizationId": org.uuidString, "personId": user.uuidString],
      ["action": "delete", "organizationId": other.uuidString],
    ])
  }

  @Test func deleteErrorsNeverAssumeSuccess() async throws {
    let server = PhoneServer([(401, #"{"code":"delete_on_web"}"#), (401, #"{"code":"fresh_sign_in"}"#),
      (409, #"{"code":"ownership_required","teams":[{"organizationId":"\#(org)","name":"B","members":[]}]}"#),
      (409, ""), (204, "")])
    let api = client(server)
    await #expect(throws: AccountError.web) { try await api.delete([], rights: false) }
    await #expect(throws: AccountError.fresh) { try await api.delete([], rights: true) }
    #expect(try await api.delete([], rights: true).first?.organizationId == org)
    await #expect(throws: AccountError.refused(409)) { try await api.delete([], rights: false) }
    #expect(try await api.delete([], rights: false).isEmpty)
    let requests = await server.requests
    #expect(requests.map(\.httpMethod) == ["DELETE", "POST", "POST", "DELETE", "DELETE"])
    #expect(requests.map { $0.url!.lastPathComponent } == ["me", "privacy", "privacy", "me", "me"])
  }
}

extension AccountPortalTests {
  @Test func invitesAreScoped() async throws {
    let server = PhoneServer([(200, "{}")])
    let api = client(server)
    let admin = PhoneOrganization(id: org, name: "Demo", role: .admin, suspended: false, plan: "Test")
    let other = PhoneOrganization(id: UUID(), name: "Other", role: .owner, suspended: false, plan: "Test")
    for team in [admin, other] {
      await #expect(throws: AccountError.unavailable) {
        try await api.invite("member@example.com", role: .owner, team: team)
      }
    }
    try await api.invite("member@example.com", role: .viewer, team: admin)
    #expect(await server.requests.count == 1)
  }
}

extension AccountPortalTests {
  @Test func exportIsPrivateAndBoundToPublishedParts() throws {
    let api = client(PhoneServer())
    let job = PhonePrivacy.Export(state: "Ready", parts: [user], expiresAt: nil)
    let request = try api.download(user, job: job)
    #expect(request.url?.path == "/api/v1/privacy/export/" + user.uuidString)
    #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture")
    #expect(throws: AccountError.unavailable) { try api.download(UUID(), job: job) }
    #expect(throws: AccountError.unavailable) {
      try api.download(user, job: .init(state: "Preparing", parts: [user], expiresAt: nil))
    }
  }
}
