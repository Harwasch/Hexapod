import Foundation
import Networking
import Testing
import Upload
@testable import AppSupport
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

private struct ReviewStore: AccountSessionStore {
  var refuseDelete = false
  func read() -> AccountSession? { nil }
  func write(_ session: AccountSession?) throws {
    if refuseDelete && session == nil { throw AccountError.unavailable }
  }
}

@MainActor struct AccountReviewTests {
  let web = URL(string: "https://example.com")!
  let person = UUID(), org = UUID()
  var profile: PhoneProfile {
    PhoneProfile(id: person, name: "Example", homeOrganizationId: org,
      organization: .init(id: org, name: "Example", role: .owner, suspended: false, plan: "Test"))
  }
  func jwt(_ seconds: Int, _ sub: String = "one", _ issuer: String = "first") -> String {
    let claims = #"{"sub":"\#(sub)","iss":"\#(issuer)","exp":\#(seconds)}"#
    return "x." + Data(claims.utf8).base64EncodedString() + ".x"
  }
  func fixture(_ server: PhoneServer, refuseDelete: Bool = false) throws -> (PhoneAccount, AccountKeeper) {
    let keeper = AccountKeeper(store: ReviewStore(refuseDelete: refuseDelete))
    var session = AccountSession(cookies: ["previous": "first"], jwt: jwt(100), email: "old@example.com", hosted: true)
    session.profile = profile
    try keeper.set(session)
    let service = NeonAuth(base: web, origin: web.absoluteString, transport: server, hosted: true)
    return (PhoneAccount(keeper: keeper, configuration: .init(baseURL: web, webBaseURL: web),
      auth: service, transport: server), keeper)
  }

  @Test func renewByPrincipal() async throws {
    for (sub, issuer) in [("one", "first"), ("other", "first"), ("one", "other")] {
      let token = jwt(4_000_000_000, sub, issuer)
      let same = sub == "one" && issuer == "first"
      let email = same ? "new@example.com" : "old@example.com"
      let body = #"{"session":{"token":"\#(token)"},"user":{"email":"\#(email)"}}"#
      let (account, keeper) = try fixture(PhoneServer([(200, body)]))
      let original = keeper.scope
      await account.refresh()
      #expect(keeper.scope == original)
      #expect(keeper.session?.usableToken == (same ? token : ""))
      #expect(keeper.session?.email == email)
      #expect(keeper.session?.lapsed == !same)
    }
  }
}

extension AccountReviewTests {
  @Test func passwordRotationKeepsThisPhoneOrRequestsSignIn() async throws {
    for renewed in [true, false] {
      let token = jwt(4_000_000_000)
      let body = #"{"session":{"token":"\#(token)"},"user":{"email":"old@example.com"}}"#
      let server = PhoneServer([(204, ""), renewed ? (200, body) : (401, "")])
      let (account, keeper) = try fixture(server)
      let scope = keeper.scope
      if renewed {
        _ = try await account.security(change: ["type": "password"])
        #expect(keeper.session?.usableToken == token)
      } else {
        await #expect(throws: AccountError.fresh) { try await account.security(change: ["type": "password"]) }
        #expect(keeper.session?.usableToken.isEmpty == true)
      }
      #expect(keeper.scope == scope)
      #expect(await server.requests.last?.value(forHTTPHeaderField: "Cookie")?.contains("two_factor") == true)
    }
  }
}

extension AccountReviewTests {
  @Test func clearRememberedPlaces() throws {
    let suite = UUID().uuidString
    let defaults = try #require(UserDefaults(suiteName: suite))
    defer { defaults.removePersistentDomain(forName: suite) }
    let keys = ["hex.currentSite.id", "hex.currentSite.name", "hex.place." + UUID().uuidString,
      "hex.latestScan", "hex.lastScanFailure"]
    for key in keys + ["hex.testing"] { defaults.set("Example", forKey: key) }
    AccountCache.clearPlaces(in: defaults)
    for key in keys { #expect(defaults.object(forKey: key) == nil) }
    #expect(defaults.string(forKey: "hex.testing") == "Example")
  }

  @Test func signOutReportsKeychainFailure() async throws {
    let (account, keeper) = try fixture(PhoneServer(), refuseDelete: true)
    await account.signOut()
    #expect(account.signOutFailed)
    #expect(keeper.session != nil)
  }
}

extension AccountReviewTests {
  @Test func deletionWithoutFreshnessCode() async throws {
    let server = PhoneServer([(403, "{}"), (403, #"{"code":"denied"}"#)])
    let api = AccountPortal(api: web, jwt: "fixture", organization: org, transport: server)
    await #expect(throws: AccountError.fresh) { try await api.delete([], rights: false) }
    await #expect(throws: AccountError.refused(403)) { try await api.delete([], rights: false) }
  }
}

extension AccountReviewTests {
  @Test func unmarkedBlipsKeepUploaderRetries() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let server = PhoneServer([(503, "{}"), (200, "{}")])
    let transport = AccountUploadTransport(inner: server, directory: directory)
    let request = URLRequest(url: web)
    #expect(try await transport.data(for: request).1.statusCode == 503)
    #expect(UploadRetryBook.load(directory) == nil)
    #expect(try await transport.data(for: request).1.statusCode == 200)
  }

  @Test func shortAndCappedDeadlines() {
    let start = Date()
    for seconds in [5, 100_000] {
      var book = UploadRetryBook(started: start)
      book.failed(UploadOutage(seconds: seconds, database: false), now: start)
      let due = start + min(Double(seconds), UploadRetryBook.cap)
      #expect(book.nextAttempt == due)
      #expect(book.decide(now: start, manual: false) == .wait(until: due))
      #expect(book.decide(now: start, manual: true) == .run)
    }
  }

  @Test func earliestDeadlineResumes() async throws {
    let timer = UploadWake()
    var count = 0
    timer.schedule(Date() + 60) { count += 10 }
    timer.schedule(Date()) { count += 1 }
    timer.schedule(Date() + 60) { count += 100 }
    for _ in 0..<100 where count == 0 { try await Task.sleep(for: .milliseconds(5)) }
    #expect(count == 1)
    timer.cancel()
  }
}

extension AccountReviewTests {
  @Test func nextPassUsesCurrentRoot() {
    let first = web.appendingPathComponent("a")
    let second = web.appendingPathComponent("b")
    let queue = CaptureUploadQueue(fixtureAPI: nil, scoped: true)
    queue.activeRoot = { first }
    let previous = LocalCapture(directory: first.appendingPathComponent("recording"), upload: nil)
    #expect(queue.passRoot(first) == first)
    #expect(queue.owns(previous))
    queue.activeRoot = { second }
    #expect(queue.passRoot(first) == second)
    #expect(!queue.owns(previous))
    #expect(queue.owns(LocalCapture(directory: second.appendingPathComponent("recording"), upload: nil)))
  }
}

extension AccountReviewTests {
  @Test func foregroundDuringRecording() async throws {
    let server = PhoneServer([(200, #"{"terms":[],"deletionAt":"2030-01-01"}"#)])
    let (_, keeper) = try fixture(server)
    let account = PhoneAccount(keeper: keeper, configuration: .init(baseURL: web), transport: server, discover: true)
    account.recording = { true }
    try? await account.reload()
    #expect(await server.requests.isEmpty)
    account.recording = { false }
    await server.pause("pending", method: "GET", after: 0)
    let refresh = Task {
      try? await account.reload()
      await server.done()
    }
    try await server.waitForPause()
    account.recording = { true }
    await server.release()
    await refresh.value
    #expect(account.pending == nil && account.profile == profile)
  }
}
