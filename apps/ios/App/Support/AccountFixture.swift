#if DEBUG
  import Foundation
  import Networking
  #if canImport(FoundationNetworking)
    import FoundationNetworking
  #endif

  /// Simulator account screens never install a real bearer or contact either service.
  private struct AccountFixture: APITransport {
    let person: UUID
    let team: UUID
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
      guard let url = request.url else { throw AccountError.unavailable }
      let data: String
      switch url.lastPathComponent {
      case "send-verification-otp", "cancel", "agree": data = "{}"
      case "email-otp": data = #"{"twoFactorRedirect":true}"#
      case "me" where url.path.hasSuffix("/people/me"):
        data = #"{"id":"\#(person)","homeOrganizationId":"\#(team)","name":"Simulated","organization":{"id":"\#(team)","name":"Example","role":"owner","suspended":false,"plan":"Example"}}"#
      case "me": data = #"{"ageConfirmed":true,"minAge":18}"#
      case "pending": data = #"{"terms":[]}"#
      case "privacy": data = #"{"recording":true}"#
      case "billing": data = #"{"status":"Trial"}"#
      case "memberships", "organizations": data = "[]"
      case "security":
        data = #"{"person":"\#(person)","org":"\#(team)","sessions":[],"twoStep":true}"#
      default: throw AccountError.unavailable
      }
      guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)
      else { throw AccountError.unavailable }
      return (Data(data.utf8), response)
    }
  }

  extension PhoneAccount {
    static func fixture() -> PhoneAccount? {
      let args = ProcessInfo.processInfo.arguments
      guard LaunchMode.current.isUITest, args.contains("-uiTestAccount"),
        let base = URL(string: "https://example.com") else { return nil }
      let server = AccountFixture(person: UUID(), team: UUID())
      let keeper = AccountKeeper(store: KeychainAccountStore(), enabled: false)
      var session = AccountSession(cookies: [:], jwt: "fixture", email: "test@example.com", hosted: true)
      session.profile = PhoneProfile(id: server.person, name: "Simulated", homeOrganizationId: server.team,
        organization: PhoneOrganization(id: server.team, name: "Example",
          role: args.contains("-uiTestViewer") ? .viewer : .owner,
          suspended: false, plan: "Example"))
      let terms = args.contains("-uiTestTerms") ? [PhoneDocument(document: "Terms", version: "2", path: "/terms")] : []
      session.pending = PendingPrivacy(terms: terms, deletionAt: args.contains("-uiTestDeletion") ? "2030-01-01" : nil)
      session.privacy = PhonePrivacy(recording: true, provider: .init(name: "Example", enabled: false),
        openai: nil, drawProvider: nil, deletion: nil, export: nil)
      if !args.contains("-uiTestEmail") { try? keeper.set(session) }
      let account = PhoneAccount(keeper: keeper, configuration: .init(baseURL: base, webBaseURL: base),
        auth: NeonAuth(base: base, origin: base.absoluteString, transport: server, hosted: true),
        transport: server, discover: session.pending?.blocked == true)
      if args.contains("-uiTestGuestRecordings") {
        let root = LaunchMode.current.homes.support.appendingPathComponent("Accounts/Guest/Captures")
        let scan = root.appendingPathComponent(UUID().uuidString)
        do {
          try FileManager.default.createDirectory(at: scan, withIntermediateDirectories: true)
          try Data().write(to: scan.appendingPathComponent("frames.jsonl"))
          account.showGuestRecordings(automatic: true)
        } catch { assertionFailure("Guest fixture unavailable") }
      }
      return account
    }
  }
#endif
