import Foundation
import Testing
import Upload
@testable import AppSupport

/// The only way into these fixtures is the code form, including after expiration.
final class TestSessionStore: AccountSessionStore, @unchecked Sendable {
  private let lock = NSLock()
  private var saved: AccountSession?
  private var reject = false
  func interruptNextWrite() { lock.withLock { reject = true } }
  func read() -> AccountSession? { lock.withLock { saved } }
  func write(_ session: AccountSession?) throws {
    try lock.withLock {
      if reject { reject = false; throw CancellationError() }
      saved = session
    }
  }
}

@MainActor struct AccountTransitionTests {
  let files = AccountHomesTests()
  let store = TestSessionStore()
  let old = "https://old.example.com"
  let next = "https://example.com"
  let ready = #"{"ageConfirmed":true,"minAge":18}"#
  let pending = #"{"terms":[{"document":"Terms","version":"2","path":"/terms"}]}"#
  let clear = #"{"terms":[]}"#
  let privacy = #"{"recording":true}"#
  var homes: RecordingHomes { RecordingHomes(support: files.support) }
  var keeper: AccountKeeper { AccountKeeper(store: store) }
  func clean() { try? files.fm.removeItem(at: files.support) }
  func profile(_ person: UUID) -> String {
    #"{"id":"\#(person)","name":"Example","homeOrganizationId":"\#(files.org)","organization":{"id":"\#(files.org)","name":"Test","role":"owner","suspended":false,"plan":"Test"}}"#
  }
  func login(_ subject: String, issuer: String, hosted: Bool) -> [(Int, String)] {
    let claims = #"{"sub":"\#(subject)","iss":"\#(issuer)","exp":100}"#
    let jwt = "x." + Data(claims.utf8).base64EncodedString() + ".x"
    return [(hosted ? 200 : 404, #"{"required":false}"#), (200, "{}"), (200, "{}"),
      (200, #"{"session":{"token":"\#(jwt)"},"user":{"email":"test@example.com"}}"#)]
  }
  func admitted(_ person: UUID) -> [(Int, String)] {
    [(200, clear), (200, ready), (200, profile(person)), (200, privacy)]
  }
  func app(_ answers: [(Int, String)], configuredOld: String? = nil, storage: RecordingHomes? = nil) -> PhoneAccount {
    let server = PhoneServer(answers)
    let web = URL(string: next)!
    let base = URL(string: (configuredOld ?? old) + "/old")!
    return PhoneAccount(keeper: keeper, configuration: .init(baseURL: web, webBaseURL: web, authBaseURL: base),
      auth: NeonAuth(base: base, origin: next, transport: server), transport: server, discover: true, homes: storage ?? homes)
  }
  func verify(_ account: PhoneAccount) async throws {
    try await account.sendCode("test@example.com")
    try await account.verify("123456")
  }
  func lapse(issuer: String? = nil, withProfile: Bool = false) async throws -> AccountSession {
    let answers = withProfile ? admitted(files.person) : [(404, ""), (200, ready), (404, "")]
    let a = app(login("first", issuer: issuer ?? old, hosted: false) + answers + [(401, "{}")])
    try await verify(a)
    let root = try homes.root(for: keeper.session)
    try files.seed(root.deletingLastPathComponent(), id: "mine")
    await a.refresh()
    guard case .lapsed = a.step else { throw AccountError.unavailable }
    return try #require(keeper.session)
  }
  func ids(_ session: AccountSession?) throws -> [String] {
    try CaptureInventory.list(at: homes.root(for: session), forPlaces: true).map(\.id)
  }
  func assertOther(_ account: PhoneAccount, previous: AccountSession) throws {
    let current = try #require(keeper.session)
    #expect(try ids(current).isEmpty)
    #expect(try ids(previous) == ["mine"])
    #expect(try homes.guestList().ids.isEmpty)
    #expect(account.guestOffer == nil)
    let currentRoot = try homes.root(for: current)
    let queue = CaptureUploadQueue(fixtureAPI: nil, scoped: true)
    queue.activeRoot = { currentRoot }
    let oldRoot = try homes.root(for: previous)
    #expect(!queue.owns(LocalCapture(directory: oldRoot.appendingPathComponent("mine"), upload: nil)))
    #expect(keeper.token(for: previous.scope).isEmpty)
  }

  @Test func differentPersonWithTerms() async throws {
    defer { clean() }
    let previous = try await lapse()
    let b = app(login("second", issuer: old, hosted: false) + [(200, pending), (200, ready), (204, "")]
      + admitted(UUID()) + [(204, "")])
    guard case .lapsed = b.step else { throw AccountError.unavailable }
    try await verify(b)
    #expect(b.pending?.blocked == true)
    try assertOther(b, previous: previous)
    try await b.resolvePending()
    try assertOther(b, previous: previous)
    await b.signOut()
    #expect(try ids(nil).isEmpty)
    let a = app(login("first", issuer: old, hosted: false) + admitted(files.person))
    try await verify(a)
    #expect(try ids(keeper.session) == ["mine"])
    #expect(try homes.guestList().ids.isEmpty)
  }

  @Test func cancelBeforeAndAfterCode() async throws {
    defer { clean() }
    let previous = try await lapse()
    let b = app(login("second", issuer: old, hosted: false))
    try await b.sendCode("test@example.com")
    await b.signOut()
    #expect(keeper.session == previous)
    let retry = app(login("second", issuer: old, hosted: false) + [(200, pending), (200, ready), (204, "")])
    try await verify(retry)
    await retry.signOut()
    #expect(try ids(nil).isEmpty)
    #expect(try homes.guestList().ids.isEmpty)
    let a = app(login("first", issuer: old, hosted: false) + admitted(files.person))
    try await verify(a)
    #expect(try ids(keeper.session) == ["mine"])
  }

  @Test func interruptionBeforeSavingTermsSession() async throws {
    defer { clean() }
    let previous = try await lapse()
    let answers = login("second", issuer: old, hosted: false) + [(200, pending), (200, ready)]
    let b = app(answers)
    store.interruptNextWrite()
    await #expect(throws: CancellationError.self) { try await verify(b) }
    #expect(keeper.session == previous)
    #expect(try ids(previous) == ["mine"])
    #expect(try ids(nil).isEmpty)
    let retry = app(answers + [(204, "")] + admitted(UUID()))
    try await verify(retry)
    try await retry.resolvePending()
    try assertOther(retry, previous: previous)
  }

  @Test func cancellationAtAgeKeepsOwner() async throws {
    defer { clean() }
    let previous = try await lapse()
    let b = app(login("second", issuer: old, hosted: false) + [(403, ""), (200, #"{"ageConfirmed":false,"minAge":18}"#)])
    try await verify(b)
    guard case .age = b.step else { throw AccountError.unavailable }
    #expect(try ids(nil).isEmpty)
    await b.signOut()
    #expect(try ids(previous) == ["mine"])
    #expect(try ids(nil).isEmpty)
  }

  @Test func pendingDeletionKeepsPriorOwner() async throws {
    defer { clean() }
    let previous = try await lapse()
    let b = app(login("second", issuer: old, hosted: false) +
      [(200, #"{"terms":[],"deletionAt":"2030-01-01"}"#), (204, "")] + admitted(UUID()))
    try await verify(b)
    try assertOther(b, previous: previous)
    try await b.resolvePending()
    try assertOther(b, previous: previous)
  }

  @Test func knownProfileStaysWithOwner() async throws {
    defer { clean() }
    let previous = try await lapse(withProfile: true)
    let b = app(login("second", issuer: old, hosted: false) + [(200, pending), (200, ready), (204, "")]
      + admitted(UUID()))
    try await verify(b)
    try await b.resolvePending()
    try assertOther(b, previous: previous)
  }
}

extension AccountTransitionTests {
  @Test func termsAfterAgeKeepSignedOutRecordingsUnassigned() async throws {
    defer { clean() }
    try files.seed(files.support, id: "guest")
    let answers: [(Int, String)] = [(403, ""), (200, #"{"ageConfirmed":false,"minAge":18}"#),
      (200, ready), (200, pending), (204, "")]
    let a = app(login("first", issuer: old, hosted: false) + answers + admitted(files.person))
    try await verify(a)
    try await a.confirmAge()
    #expect(a.pending?.blocked == true)
    try await a.resolvePending()
    #expect(try ids(keeper.session).isEmpty)
    #expect(a.guestOffer?.ids == ["guest"])
  }
}
extension AccountTransitionTests {
  @Test func approvedIssuerMove() async throws {
    defer { clean() }
    _ = try await lapse()
    let a = app(login("first", issuer: next, hosted: true) + admitted(files.person))
    try await verify(a)
    #expect(try ids(keeper.session) == ["mine"])
    #expect(try homes.guestList().ids.isEmpty)
  }

  @Test func approvedMoveAfterEarlierFiling() async throws {
    defer { clean() }
    _ = try await lapse()
    let b = app(login("second", issuer: next, hosted: true) + admitted(UUID()) + [(204, "")])
    try await verify(b)
    #expect(try ids(keeper.session).isEmpty)
    await b.signOut()
    let a = app(login("first", issuer: next, hosted: true) + [(200, pending), (200, ready), (204, "")]
      + admitted(files.person))
    try await verify(a)
    #expect(try ids(keeper.session).isEmpty)
    try await a.resolvePending()
    #expect(try ids(keeper.session) == ["mine"])
  }

  @Test func otherIssuerPairsStaySeparate() async throws {
    let third = "https://other.example.com"
    for (before, after, hosted, configured) in [
      (old, third, true, old), (third, next, true, old), (next, old, false, old),
      (old, next, false, old), (old, next, true, third), (old, next + "/extra", true, old),
      (old, next + ":8443", true, old), (old, next + ".example.com", true, old),
    ] {
      let flow = AccountTransitionTests()
      defer { flow.clean() }
      let previous = try await flow.lapse(issuer: before)
      let other = flow.app(login("first", issuer: after, hosted: hosted) + admitted(UUID()), configuredOld: configured)
      try await flow.verify(other)
      try flow.assertOther(other, previous: previous)
    }
  }

  @Test func unacceptedReplacementCannotAdopt() async throws {
    defer { clean() }
    let previous = try await lapse()
    let denied = app(login("first", issuer: next, hosted: true) + [(200, clear), (200, ready), (403, "")])
    await #expect(throws: AccountError.refused(403)) { try await verify(denied) }
    #expect(keeper.session == previous)
    #expect(try homes.root(for: previous).path == files.support.appendingPathComponent("Captures").path)
    #expect(try ids(previous) == ["mine"])
    let other = app(login("second", issuer: next, hosted: true) + admitted(UUID()))
    try await verify(other)
    try assertOther(other, previous: previous)
  }
}

extension AccountTransitionTests {
  @Test func issuerMoveSurvivesKeychainInterruption() async throws {
    defer { clean() }
    let previous = try await lapse()
    let answers = login("first", issuer: next, hosted: true) + admitted(files.person)
    let a = app(answers)
    store.interruptNextWrite()
    await #expect(throws: CancellationError.self) { try await verify(a) }
    #expect(try ids(previous) == ["mine"])
    #expect(try ids(nil).isEmpty)
    #expect(keeper.session == previous)
    try await verify(app(answers))
    #expect(try ids(keeper.session) == ["mine"])
    #expect(try homes.root(for: previous).path == homes.root(for: keeper.session).path)
  }
}

extension AccountTransitionTests {
  @Test func cameraOwnsRootFromSelectionToEnd() async throws {
    defer { clean() }
    let a = app(login("first", issuer: old, hosted: false) + admitted(files.person)
      + [(200, #"{"terms":[],"deletionAt":"2030-01-01"}"#)])
    try await verify(a)
    let directories = RecordingDirectories.shared
    let root = try homes.root(for: keeper.session)
    let directory = directories.reserve {
      #expect(directories.hasActive)
      return root
    }
    defer { directories.end(directory) }
    #expect(directory.deletingLastPathComponent().path == root.path)
    #expect(directories.contains(directory))
    try await a.reload()
    #expect(a.pending?.blocked == false)
    directories.end(directory)
    #expect(!directories.hasActive)
    try await a.reload()
    #expect(a.pending?.deletionAt != nil)
  }
}

extension AccountTransitionTests {
  @Test func subjectComparisonUsesExactBytes() async throws {
    defer { clean() }
    let a = app(login("e\u{301}", issuer: old, hosted: false) +
      [(404, ""), (200, ready), (404, ""), (401, "{}")])
    try await verify(a)
    try files.seed(files.support, id: "mine")
    await a.refresh()
    let previous = try #require(keeper.session)
    let b = app(login("\u{E9}", issuer: old, hosted: false) + admitted(UUID()))
    try await verify(b)
    try assertOther(b, previous: previous)
  }

  @Test func retainReleasedLayoutWhenServicesAreOff() async throws {
    defer { clean() }
    try files.seed(files.support, id: "legacy")
    let a = app(login("first", issuer: old, hosted: false) + [(404, ""), (200, ready), (404, "")])
    try await verify(a)
    #expect(try homes.root(for: keeper.session).path == files.support.appendingPathComponent("Captures").path)
    #expect(try ids(keeper.session) == ["legacy"])
    #expect(!files.fm.fileExists(atPath: files.support.appendingPathComponent("Accounts").path))
  }
}

extension AccountTransitionTests {
  @Test func identityCannotChangeProfileOnRenewedLogin() async throws {
    for hosted in [true, false] {
      let flow = AccountTransitionTests()
      defer { flow.clean() }
      let previous = try await flow.lapse(withProfile: true)
      let replacement = flow.app(flow.login("first", issuer: hosted ? flow.next : flow.old, hosted: hosted)
        + flow.admitted(UUID()))
      await #expect(throws: AccountError.unavailable) { try await flow.verify(replacement) }
      #expect(flow.keeper.session == previous)
      #expect(try flow.ids(previous) == ["mine"])
    }
  }

  @Test func cancelDuringReplacementAdmission() async throws {
    defer { clean() }
    let previous = try await lapse()
    let server = PhoneServer(login("second", issuer: old, hosted: false) + [(200, pending), (200, ready)])
    let web = URL(string: next)!
    let base = URL(string: old + "/old")!
    let b = PhoneAccount(keeper: keeper, configuration: .init(baseURL: web, webBaseURL: web, authBaseURL: base),
      auth: NeonAuth(base: base, origin: next, transport: server), transport: server, discover: true, homes: homes)
    await server.pause("me", method: "GET", after: 5)
    let task = Task {
      try? await verify(b)
      await server.done()
    }
    try await server.waitForPause()
    await b.signOut()
    await server.release()
    await task.value
    #expect(keeper.session == previous)
    #expect(try ids(previous) == ["mine"])
    #expect(b.pending == nil)
    #expect(try homes.root(for: previous).path == files.support.appendingPathComponent("Captures").path)
  }
}

extension AccountTransitionTests {
  @Test func replacementWithoutProfilesStillProtectsSavedOwner() async throws {
    defer { clean() }
    let previous = try await lapse()
    let answers: [(Int, String)] = [(404, ""), (200, ready), (404, "")]
    let b = app(login("second", issuer: old, hosted: false) + answers + [(204, "")])
    try await verify(b)
    try assertOther(b, previous: previous)
    await b.signOut()
    #expect(try ids(nil).isEmpty)
    let a = app(login("first", issuer: old, hosted: false) + answers)
    try await verify(a)
    #expect(try ids(keeper.session) == ["mine"])
  }
}
