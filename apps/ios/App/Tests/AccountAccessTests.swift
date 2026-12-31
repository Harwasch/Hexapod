import Foundation
import Testing
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private struct VolatileStore: AccountSessionStore {
  func read() -> AccountSession? { nil }
  func write(_ session: AccountSession?) throws {}
}

@MainActor struct AccountAccessTests {
  let web = URL(string: "https://example.com")!
  let org = UUID(), person = UUID()
  var profile: String {
    #"{"id":"\#(person)","homeOrganizationId":"\#(org)","name":"Test","organization":{"id":"\#(org)","name":"Test","role":"editor","suspended":false,"plan":"Example"}}"#
  }
  let admitted = #"{"ageConfirmed":true,"minAge":18}"#
  let pending = #"{"terms":[]}"#
  var signedIn: String {
    let claims = Data(#"{"sub":"sample","exp":4000000000}"#.utf8).base64EncodedString()
    return #"{"session":{"token":"x.\#(claims).x"},"user":{"email":"test@example.com"}}"#
  }

  func fixture(_ server: PhoneServer) -> (PhoneAccount, AccountKeeper) {
    let keeper = AccountKeeper(store: VolatileStore())
    let legacy = NeonAuth(base: web.appendingPathComponent("old"), origin: web.absoluteString, transport: server)
    let account = PhoneAccount(keeper: keeper, configuration: .init(baseURL: web, webBaseURL: web),
      auth: legacy, transport: server, discover: true)
    return (account, keeper)
  }

  @Test func challengeHoldsCredentialsUntilFactorAndAge() async throws {
    for backup in [true, false] {
      let server = PhoneServer([(200, #"{"required":false}"#), (200, "{}"),
        (200, #"{"twoFactorRedirect":true}"#), (200, "{}"), (200, signedIn),
        (200, pending), (200, #"{"ageConfirmed":false,"minAge":18}"#), (200, admitted),
        (200, profile), (200, #"{"recording":false,"provider":{"name":"Example","enabled":false}}"#)])
      let (account, keeper) = fixture(server)
      try await account.sendCode("test@example.com")
      try await account.verify("111111")
      #expect(account.challenged && keeper.session == nil)
      try await account.factor(backup ? "a-b" : "111111", backup: backup)
      #expect(keeper.session == nil)
      guard case .age(_, 18) = account.step else { Issue.record("Age"); return }
      try await account.confirmAge()
      #expect(account.profile?.id == person)
      #expect(keeper.session?.allowsRecording == false)
      #expect(keeper.session?.allowsProvider == false)
      let calls = await server.requests
      #expect(calls[3].url?.lastPathComponent == (backup ? "verify-backup-code" : "verify-totp"))
      #expect(calls[3].value(forHTTPHeaderField: "Cookie")?.contains("two_factor") == true)
      #expect(calls[1].url?.path == "/auth/email-otp/send-verification-otp")
    }
  }

  @Test func offUsesOriginalServiceAndSession() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (404, ""), (200, admitted), (404, ""), (200, "{}")])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    try await account.verify("123456")
    #expect(keeper.session?.allowsProvider == true)
    #expect(account.profile == nil && account.privacy == nil)
    await account.signOut()
    #expect(keeper.session == nil)
    let calls = await server.requests
    #expect(calls[1].url?.path == "/old/email-otp/send-verification-otp")
    #expect(calls.last?.url?.path == "/old/sign-out")
  }

  @Test func pendingDeletionCanOnlyCancel() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (200, #"{"deletionAt":"2030-01-01","terms":[]}"#), (204, ""), (200, pending),
      (200, admitted), (200, profile), (200, #"{"recording":true}"#)])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    try await account.verify("111111")
    #expect(account.pending?.deletionAt != nil)
    #expect(keeper.session?.usableToken == "")
    #expect(keeper.session?.allowsRecording == false)
    #expect(keeper.session?.allowsProvider == false)
    #expect(await server.requests.count == 5)
    try await account.resolvePending()
    #expect(account.profile?.id == person)
    #expect(keeper.session?.allowsRecording == true)
    #expect(keeper.session?.allowsProvider == false)
    #expect(await server.requests[5].url?.lastPathComponent == "cancel")
  }

  @Test func updatedTermsBlockUntilConfirmed() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (200, #"{"terms":[{"document":"Privacy","version":"2","path":"/privacy"}]}"#),
      (200, admitted), (409, "")])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    try await account.verify("111111")
    #expect(keeper.session?.usableToken == "")
    await #expect(throws: AccountError.refused(409)) { try await account.resolvePending() }
    #expect(keeper.session?.usableToken == "")
    #expect(await server.requests.last?.url?.lastPathComponent == "agree")
  }

  @Test func scopeAndRenewal() throws {
    let keeper = AccountKeeper(store: VolatileStore())
    let guest = keeper.scope
    var session = AccountSession(cookies: [:], jwt: "old", email: "a@example.com")
    session.profile = try JSONDecoder().decode(PhoneProfile.self, from: Data(profile.utf8))
    try keeper.set(session)
    let mine = keeper.scope
    #expect(guest != mine)
    session.jwt = "fresh"
    try keeper.set(session)
    #expect(keeper.token(for: mine) == "fresh")
    session.profile = try JSONDecoder().decode(PhoneProfile.self,
      from: Data(profile.replacingOccurrences(of: org.uuidString, with: UUID().uuidString).utf8))
    try keeper.set(session)
    #expect(keeper.token(for: mine).isEmpty)
    session.profile = try JSONDecoder().decode(PhoneProfile.self,
      from: Data(profile.replacingOccurrences(of: person.uuidString, with: UUID().uuidString).utf8))
    try keeper.set(session)
    #expect(keeper.token(for: mine).isEmpty)
    try keeper.set(nil)
    #expect(keeper.token(for: mine).isEmpty)
  }
}

extension AccountAccessTests {
  @Test func securityBindsBothIds() async throws {
    let result = #"{"person":"\#(person)","org":"\#(org)","twoStep":true,"sessions":[]}"#
    let server = PhoneServer([(200, result), (200, result.replacingOccurrences(of: org.uuidString,
      with: UUID().uuidString)), (200, result.replacingOccurrences(of: person.uuidString,
      with: UUID().uuidString)), (204, "")])
    let service = NeonAuth(base: web, origin: web.absoluteString, transport: server, hosted: true)
    var session = AccountSession(cookies: ["example": "fixture"], jwt: "test", email: "test@example.com")
    session.profile = try JSONDecoder().decode(PhoneProfile.self, from: Data(profile.utf8))
    #expect(try await service.security(session)?.twoStep == true)
    for _ in 0..<2 {
      await #expect(throws: AccountError.unavailable) { try await service.security(session) }
    }
    _ = try await service.security(session, change: ["type": "revokeSession", "id": "other"])
    let calls = await server.requests
    #expect(calls.allSatisfy { $0.value(forHTTPHeaderField: "X-Organization") == org.uuidString.lowercased() })
    #expect(calls.allSatisfy { $0.value(forHTTPHeaderField: "X-Person") == person.uuidString.lowercased() })
    #expect(calls.last?.httpMethod == "POST")
  }

  @Test func wrongSelectionCannotChangeAccount() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (404, ""), (200, admitted), (200, profile), (404, ""), (200, admitted), (200, profile),
      (404, ""), (200, admitted), (200, profile.replacingOccurrences(of: person.uuidString,
        with: UUID().uuidString))])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    try await account.verify("111111")
    let original = keeper.session
    await #expect(throws: AccountError.unavailable) { try await account.reload(selecting: UUID()) }
    await #expect(throws: AccountError.unavailable) { try await account.reload() }
    #expect(keeper.session == original)
  }
}

extension AccountAccessTests {
  @Test func providerCheckPrecedesTransmission() async throws {
    let server = PhoneServer([(200, #"{"recording":true,"provider":{"name":"Example","enabled":false}}"#),
      (200, #"{"recording":true,"provider":{"name":"Example","enabled":true}}"#)])
    let keeper = AccountKeeper(store: VolatileStore())
    var session = AccountSession(cookies: [:], jwt: "test", email: "test@example.com")
    session.profile = try JSONDecoder().decode(PhoneProfile.self, from: Data(profile.utf8))
    session.pending = PendingPrivacy(terms: [], deletionAt: nil)
    try keeper.set(session)
    let gate = ProviderAccess(keeper: keeper, scope: keeper.scope, api: web, transport: server)
    var request = URLRequest(url: web)
    request.setValue("Bearer test", forHTTPHeaderField: "Authorization")
    await #expect(throws: AccountError.unavailable) { try await gate.authorize(request) }
    #expect(await server.requests.isEmpty)
    session.privacy = try JSONDecoder().decode(PhonePrivacy.self,
      from: Data(#"{"recording":true,"provider":{"name":"Example","enabled":true}}"#.utf8))
    try keeper.set(session)
    await #expect(throws: AccountError.unavailable) { try await gate.authorize(request) }
    let allowed = try await gate.authorize(request)
    #expect(allowed.value(forHTTPHeaderField: "X-Organization") == org.uuidString.lowercased())
    try keeper.set(nil)
    await #expect(throws: AccountError.unavailable) { try await gate.authorize(request) }
  }

  @Test func serverConsentOverridesLocalChoice() {
    var session = AccountSession(cookies: [:], jwt: "test", email: "test@example.com")
    #expect(ScanConsent.allowed(session, local: true))
    #expect(!ScanConsent.allowed(session, local: false))
    session.pending = PendingPrivacy(terms: [], deletionAt: nil)
    #expect(!ScanConsent.allowed(session, local: true))
    session.privacy = PhonePrivacy(recording: true, provider: nil, openai: nil,
      drawProvider: nil, deletion: nil, export: nil)
    #expect(ScanConsent.allowed(session, local: false))
    session.lapsed = true
    #expect(!ScanConsent.allowed(session, local: true))
  }
}

extension AccountAccessTests {
  @Test func agePrecedesRestrictedPendingRoute() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (403, ""), (200, #"{"ageConfirmed":false,"minAge":18}"#), (200, admitted),
      (200, pending), (200, profile), (200, #"{"recording":true}"#)])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    try await account.verify("111111")
    #expect(keeper.session == nil)
    try await account.confirmAge()
    #expect(keeper.session?.privacy?.recording == true)
    #expect(await server.requests[7].url?.lastPathComponent == "pending")
  }

  @Test func ageDenialIsNotASwitch() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (403, ""), (200, admitted), (404, "")])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    await #expect(throws: AccountError.refused(403)) { try await account.verify("111111") }
    #expect(keeper.session == nil)
  }

  @Test func signOutWinsPendingProfile() async throws {
    let server = PhoneServer([(404, ""), (200, "{}"), (200, "{}"), (200, signedIn),
      (404, ""), (200, admitted), (200, profile)])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    await server.pause("me", method: "GET", after: 6)
    let signIn = Task {
      try? await account.verify("111111")
      await server.done()
    }
    try await server.waitForPause()
    await account.signOut()
    await server.release()
    await signIn.value
    #expect(keeper.session == nil && account.step == .signedOut)
  }
}

extension AccountAccessTests {
  @Test func signOutOfflineRevokesOriginalSessionOnNextWake() async throws {
    let server = PhoneServer([(200, #"{"required":false}"#), (200, "{}"), (200, "{}"), (200, signedIn),
      (404, ""), (200, admitted), (404, ""), (503, ""), (204, "")])
    let (account, keeper) = fixture(server)
    try await account.sendCode("test@example.com")
    try await account.verify("111111")
    await account.signOut()
    #expect(keeper.session == nil)
    await account.refresh()
    await account.refresh()
    let calls = await server.requests.filter { $0.url?.path == "/auth/sign-out" }
    #expect(calls.count == 2)
    #expect(calls.allSatisfy { $0.value(forHTTPHeaderField: "Cookie")?.contains("fixture") == true })
  }
}

extension AccountAccessTests {
  @Test func guestProviderIsOffWhenRightsAreEnabled() async throws {
    let server = PhoneServer([(404, ""), (403, ""), (503, "")])
    let keeper = AccountKeeper(store: VolatileStore())
    let gate = ProviderAccess(keeper: keeper, scope: keeper.scope, api: web, transport: server)
    var request = URLRequest(url: web)
    request.httpBody = Data("question".utf8)
    _ = try await gate.authorize(request)
    for _ in 0..<2 {
      await #expect(throws: (any Error).self) { try await gate.authorize(request) }
    }
    #expect(await server.requests.allSatisfy { $0.httpBody == nil })
  }

  @Test func boundTransportChecksPersonTeamAndRecordingOnEveryAttempt() async throws {
    let server = PhoneServer([(200, "{}")])
    let keeper = AccountKeeper(store: VolatileStore())
    var session = AccountSession(cookies: [:], jwt: "test", email: "test@example.com")
    session.profile = try JSONDecoder().decode(PhoneProfile.self, from: Data(profile.utf8))
    session.pending = PendingPrivacy(terms: [], deletionAt: nil)
    try keeper.set(session)
    let transport = AccountUploadTransport(inner: server, directory: FileManager.default.temporaryDirectory
      .appendingPathComponent(UUID().uuidString), binding: keeper.scope, keeper: keeper)
    var request = URLRequest(url: web)
    request.setValue("Bearer test", forHTTPHeaderField: "Authorization")
    await #expect(throws: (any Error).self) { try await transport.data(for: request) }
    session.privacy = try JSONDecoder().decode(PhonePrivacy.self, from: Data(#"{"recording":true}"#.utf8))
    try keeper.set(session)
    request.setValue("1", forHTTPHeaderField: "X-Hex-Refine")
    await #expect(throws: (any Error).self) { try await transport.data(for: request) }
    request.setValue(nil, forHTTPHeaderField: "X-Hex-Refine")
    _ = try await transport.data(for: request)
    request.setValue("Bearer another", forHTTPHeaderField: "Authorization")
    await #expect(throws: (any Error).self) { try await transport.data(for: request) }
    session.profile = try JSONDecoder().decode(PhoneProfile.self,
      from: Data(profile.replacingOccurrences(of: org.uuidString, with: UUID().uuidString).utf8))
    try keeper.set(session)
    request.setValue("Bearer test", forHTTPHeaderField: "Authorization")
    await #expect(throws: (any Error).self) { try await transport.data(for: request) }
    let sent = await server.requests
    #expect(sent.count == 1)
    #expect(sent.first?.value(forHTTPHeaderField: "X-Organization") == org.uuidString.lowercased())
  }
}

extension AccountAccessTests {
  @Test func providerRequiresSameCompanySessionAndBearer() async throws {
    let allowed = #"{"recording":true,"provider":{"name":"Example","enabled":true}}"#
    let server = PhoneServer([(200, allowed.replacingOccurrences(of: "Example", with: "Different")), (200, allowed)])
    let keeper = AccountKeeper(store: VolatileStore())
    var current = AccountSession(cookies: [:], jwt: "fixture", email: "test@example.com")
    current.pending = PendingPrivacy(terms: [], deletionAt: nil)
    current.profile = try JSONDecoder().decode(PhoneProfile.self, from: Data(profile.utf8))
    current.privacy = try JSONDecoder().decode(PhonePrivacy.self, from: Data(allowed.utf8))
    try keeper.set(current)
    let gate = ProviderAccess(keeper: keeper, scope: keeper.scope, api: web, transport: server)
    var request = URLRequest(url: web)
    request.setValue("Bearer other", forHTTPHeaderField: "Authorization")
    await #expect(throws: AccountError.unavailable) { try await gate.authorize(request) }
    #expect(await server.requests.isEmpty)
    request.setValue("Bearer fixture", forHTTPHeaderField: "Authorization")
    await #expect(throws: AccountError.unavailable) { try await gate.authorize(request) }
    #expect(await server.requests.count == 1)
    await server.pause("privacy", method: "GET", after: 1)
    let check = Task { [request] in
      let result = try? await gate.authorize(request)
      await server.done()
      return result
    }
    try await server.waitForPause()
    try keeper.set(nil)
    await server.release()
    #expect(await check.value == nil)
  }
}
