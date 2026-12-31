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
    let directories = RecordingDirectories.shared
    let first = directories.reserve { web }
    try? await account.reload()
    #expect(await server.requests.isEmpty)
    directories.end(first)
    await server.pause("pending", method: "GET", after: 0)
    let refresh = Task {
      try? await account.reload()
      await server.done()
    }
    try await server.waitForPause()
    let second = directories.reserve { web }
    defer { directories.end(second) }
    await server.release()
    await refresh.value
    #expect(account.pending == nil && account.profile == profile)
  }
}

extension AccountReviewTests {
  @Test func guestVersionFollowsOnlyAnExplicitChoice() async throws {
    let suite = UUID().uuidString
    let defaults = try #require(UserDefaults(suiteName: suite))
    defer { defaults.removePersistentDomain(forName: suite) }
    let policy = GuestConsent(defaults: defaults)
    let server = PhoneServer([(200, #"{"dataExport":true,"versions":{"recording":"v1"}}"#),
      (200, #"{"dataExport":true,"versions":{"recording":"v2"}}"#), (503, "{}")])
    try await policy.refresh(api: web, transport: server)
    #expect(policy.version == "v1")
    var request = URLRequest(url: web.appendingPathComponent("captures/bundles"))
    #expect(throws: AccountError.unavailable) { try policy.apply(to: &request) }
    policy.accept("v1")
    try policy.apply(to: &request)
    #expect(request.value(forHTTPHeaderField: "X-Recording-Consent") == "v1")
    let restarted = GuestConsent(defaults: defaults)
    try await restarted.refresh(api: web, transport: server)
    restarted.accept("v1")
    #expect(throws: AccountError.unavailable) { try restarted.apply(to: &request) }
    await #expect(throws: (any Error).self) { try await restarted.refresh(api: web, transport: server) }
    #expect(restarted.version == "v2")
    restarted.accept("v2")
    try restarted.apply(to: &request)
    #expect(request.value(forHTTPHeaderField: "X-Recording-Consent") == "v2")
    let calls = await server.requests
    #expect(calls.allSatisfy { $0.url?.path == "/privacy/capabilities" &&
      $0.value(forHTTPHeaderField: "Cache-Control") == "no-store" &&
      $0.value(forHTTPHeaderField: "Authorization") == nil && !$0.httpShouldHandleCookies })
  }

  @Test func disabledConsentLeavesRequestsUnchanged() async throws {
    let server = PhoneServer([(404, "")])
    let policy = GuestConsent()
    try await policy.refresh(api: web, transport: server)
    try await policy.refresh(api: web, transport: server)
    var request = URLRequest(url: web)
    request.setValue("Bearer fixture", forHTTPHeaderField: "Authorization")
    let headers = request.allHTTPHeaderFields
    try policy.apply(to: &request)
    #expect(request.allHTTPHeaderFields == headers)
    let keeper = AccountKeeper(store: ReviewStore())
    let gate = ProviderAccess(keeper: keeper, scope: keeper.scope, api: web, transport: server, guest: policy)
    let approved = try await gate.authorize(request)
    #expect(approved.allHTTPHeaderFields == headers)
    #expect(await server.requests.count == 1)
  }

  @Test func versionedChoicesUseThePresentedVersion() async throws {
    let server = PhoneServer([(204, ""), (204, "")])
    let api = AccountPortal(api: web, jwt: "fixture", organization: org, transport: server)
    try await api.choose(.recording, enabled: true, version: "r2")
    try await api.choose(.provider, enabled: true, version: "p3")
    let requests = await server.requests
    let choices = try requests.map { try JSONSerialization.jsonObject(with: $0.httpBody!) as? [String: Any] }
    #expect(choices.compactMap { $0?["version"] as? String } == ["r2", "p3"])
  }
}

extension AccountReviewTests {
  @Test func releasedUploadRequestAndQueueMatchWhenOff() async throws {
    let api = web.appendingPathComponent("api/v1/captures/bundles")
    let device = PhoneInstance(store: MemoryInstances())
    let server = PhoneServer([(503, "{}"), (503, "{}")])
    let released = PhoneHistory.UploadTransport(inner: server, phone: device)
    let keeper = AccountKeeper(store: ReviewStore())
    let original = AccountSession(cookies: [:], jwt: jwt(4_000_000_000), email: "a@example.com")
    try keeper.set(original)
    let support = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let capture = LocalCapture(directory: support.appendingPathComponent("Captures/one"), upload: nil)
    let queue = CaptureUploadQueue(fixtureAPI: nil, scoped: true)
    let root = try RecordingHomes(support: support).root(for: original)
    queue.activeRoot = { root }
    #expect(queue.owns(capture))
    #expect(queue.passRoot(root).path == support.appendingPathComponent("Captures").path)
    let bound = AccountUploadTransport(inner: released, directory: capture.uploadDirectory,
      binding: keeper.scope, keeper: keeper)
    var request = URLRequest(url: api.appendingPathComponent(UUID().uuidString))
    request.httpMethod = "PUT"
    request.httpBody = Data("{}".utf8)
    request.setValue("Bearer " + original.jwt, forHTTPHeaderField: "Authorization")
    let first = try await released.data(for: request)
    let next = try await bound.data(for: request)
    #expect(first.1.statusCode == next.1.statusCode)
    let calls = await server.requests
    #expect(calls.count == 2)
    #expect(calls.first?.url == calls.last?.url)
    #expect(calls.first?.httpMethod == calls.last?.httpMethod)
    #expect(calls.first?.httpBody == calls.last?.httpBody)
    #expect(calls.first?.allHTTPHeaderFields == calls.last?.allHTTPHeaderFields)
    #expect(UploadRetryBook.load(capture.uploadDirectory) == nil)
  }
}

private struct ShortHold: APITransport {
  let status: Int
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
      headerFields: ["Retry-After": "5"])!)
  }
}

extension AccountReviewTests {
  @Test func only503HonorsHeaderAlone() async throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let request = URLRequest(url: web)
    let other = AccountUploadTransport(inner: ShortHold(status: 502), directory: directory)
    #expect(try await other.data(for: request).1.statusCode == 502)
    #expect(UploadRetryBook.load(directory) == nil)
    let upload = AccountUploadTransport(inner: ShortHold(status: 503), directory: directory)
    await #expect(throws: UploadOutage.self) { try await upload.data(for: request) }
    let book = try #require(UploadRetryBook.load(directory))
    #expect(book.unavailable == false)
    #expect(book.nextAttempt == book.started + 5)
  }
}

private struct RetryHeader: APITransport {
  let value: String
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 503, httpVersion: nil,
      headerFields: ["Retry-After": value])!)
  }
}

extension AccountReviewTests {
  @Test func boundEveryRetryHeader() async throws {
    for value in ["0", "-2", "1", "5", "30000", "invalid", "999999999999999999999999999999"] {
      let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
      defer { try? FileManager.default.removeItem(at: directory) }
      let upload = AccountUploadTransport(inner: RetryHeader(value: value), directory: directory)
      await #expect(throws: UploadOutage.self) { try await upload.data(for: URLRequest(url: web)) }
      let book = try #require(UploadRetryBook.load(directory))
      let until = try #require(book.nextAttempt)
      let delay = until.timeIntervalSince(book.started)
      #expect(delay >= 1 && delay <= UploadRetryBook.cap)
      if value == "5" { #expect(delay == 5) }
      if Int(value) == nil { #expect(delay == UploadRetryBook.base) }
      #expect(book.decide(now: book.started, manual: true) == .run)
    }
  }
}
