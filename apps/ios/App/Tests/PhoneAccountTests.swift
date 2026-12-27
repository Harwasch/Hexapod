import Foundation
import Networking
import Testing

@testable import AppSupport

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Answers in order and keeps what was asked.
private final class Script: APITransport, @unchecked Sendable {
  struct Answer { var status = 200; var body = "{}"; var headers: [String: String] = [:] }
  private let lock = NSLock()
  private var answers: [String: [Answer]]
  private var log: [URLRequest] = []
  init(_ answers: [String: [Answer]]) { self.answers = answers }
  var requests: [URLRequest] { lock.withLock { log } }
  func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    let answer: Answer? = lock.withLock {
      log.append(request)
      let key = "\(request.httpMethod ?? "GET") \(request.url!.lastPathComponent)"
      guard var left = answers[key], !left.isEmpty else { return nil }
      let next = left.removeFirst()
      answers[key] = left
      return next
    }
    guard let answer else { throw URLError(.notConnectedToInternet) }
    return (Data(answer.body.utf8), HTTPURLResponse(url: request.url!, statusCode: answer.status,
      httpVersion: nil, headerFields: answer.headers)!)
  }
}

private final class MemoryStore: AccountSessionStore, @unchecked Sendable {
  var saved: AccountSession?
  func read() -> AccountSession? { saved }
  func write(_ session: AccountSession?) throws { saved = session }
}

private func jwt(_ seconds: TimeInterval, _ tag: String = "a") -> String {
  let exp = Date().addingTimeInterval(seconds).timeIntervalSince1970
  let body = Data(#"{"exp":\#(exp),"sub":"\#(tag)??>>"}"#.utf8).base64EncodedString()
    .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
    .replacingOccurrences(of: "=", with: "")
  return "e30.\(body).sig"
}

private let cookie = "__Secure-neon-auth.session_token"
private let user = #"{"session":{},"user":{"email":"a@example.com"}}"#

@MainActor private struct Fixture {
  let neon: Script, api: Script, store = MemoryStore()
  let keeper: AccountKeeper, account: PhoneAccount
  init(neon: [String: [Script.Answer]] = [:], api: [String: [Script.Answer]] = [:],
    session: AccountSession? = nil) {
    self.neon = Script(neon)
    self.api = Script(api)
    store.saved = session
    keeper = AccountKeeper(store: store)
    account = PhoneAccount(keeper: keeper,
      configuration: ServiceConfiguration(baseURL: URL(string: "https://api.example"),
        webBaseURL: URL(string: "https://web.example")),
      auth: NeonAuth(base: URL(string: "https://auth.example/db/auth")!, origin: "https://web.example",
        transport: self.neon),
      transport: self.api)
  }
}

private func signIn(_ token: String) -> [String: [Script.Answer]] {
  [
    "POST send-verification-otp": [.init()],
    "POST email-otp": [.init(headers: ["Set-Cookie": "\(cookie)=s1%3D; Path=/; Secure; HttpOnly"])],
    "GET get-session": [.init(body: user, headers: ["set-auth-jwt": token])],
    "POST sign-out": [.init()],
  ]
}

@MainActor struct PhoneAccountTests {
  @Test func emailCodeSignsInAfterTheAgeCheck() async throws {
    let token = jwt(900)
    let f = Fixture(neon: signIn(token), api: [
      "GET me": [.init(body: #"{"ageConfirmed":false,"minAge":18}"#)],
      "POST age": [.init(body: #"{"ageConfirmed":true,"minAge":18,"founder":false}"#)],
    ])
    try await f.account.sendCode(" A@Example.com ")
    #expect(f.account.step == .code(email: "a@example.com"))
    try await f.account.verify("123 456")
    guard case .age(_, 18) = f.account.step else { Issue.record("no age check"); return }
    // Nothing is usable, or saved, until they answer.
    #expect(f.keeper.session == nil && f.store.saved == nil)

    try await f.account.confirmAge()
    #expect(f.account.step == .signedIn(email: "a@example.com", founder: false))
    #expect(f.store.saved?.jwt == token && f.store.saved?.cookies == [cookie: "s1%3D"])
    #expect(f.api.requests.allSatisfy {
      $0.value(forHTTPHeaderField: "Authorization") == "Bearer " + token
    })
    let body = try #require(f.neon.requests[1].httpBody)
    #expect(try JSONDecoder().decode([String: String].self, from: body)
      == ["email": "a@example.com", "otp": "123456"])
    #expect(f.neon.requests.allSatisfy { $0.value(forHTTPHeaderField: "Origin") == "https://web.example" })
    #expect(f.neon.requests[2].value(forHTTPHeaderField: "Cookie") == "\(cookie)=s1%3D")
  }

  @Test func sayingNoToTheAgeCheckLeavesNothing() async throws {
    let f = Fixture(neon: signIn(jwt(900)),
      api: ["GET me": [.init(body: #"{"ageConfirmed":false,"minAge":18}"#)]])
    try await f.account.sendCode("a@example.com")
    try await f.account.verify("123456")
    await f.account.signOut()
    #expect(f.account.step == .signedOut && f.keeper.session == nil)
    #expect(f.neon.requests.last?.url?.lastPathComponent == "sign-out")
    #expect(f.neon.requests.last?.value(forHTTPHeaderField: "Cookie") == "\(cookie)=s1%3D")
  }

  @Test func aWrongCodeSaysSo() async throws {
    let f = Fixture(neon: [
      "POST send-verification-otp": [.init()],
      "POST email-otp": [.init(status: 400, body: #"{"code":"INVALID_OTP"}"#), .init(status: 429)],
    ])
    try await f.account.sendCode("a@example.com")
    await #expect(throws: AccountError.code) { try await f.account.verify("000000") }
    await #expect(throws: AccountError.tooMany) { try await f.account.verify("000000") }
    #expect(f.account.step == .code(email: "a@example.com"))
  }

  @Test func aRefusedEmailIsNotCalledAWrongCode() async throws {
    let f = Fixture(neon: ["POST send-verification-otp": [.init(status: 400), .init(status: 403)]])
    await #expect(throws: AccountError.refused(400)) { try await f.account.sendCode("a@example") }
    await #expect(throws: AccountError.refused(403)) { try await f.account.sendCode("a@example") }
    #expect(f.account.step == .signedOut)
  }

  @Test func aTokenNearItsEndIsRenewedAndTheFounderFlagKept() async {
    let fresh = jwt(900, "b")
    let f = Fixture(neon: ["GET get-session": [.init(body: user, headers: [
      "set-auth-jwt": fresh, "Set-Cookie": "\(cookie)=s2; Path=/",
    ])]], session: .init(cookies: [cookie: "s1"], jwt: jwt(60), email: "a@example.com", founder: true))
    async let one: Void = f.account.refresh()
    async let two: Void = f.account.refresh()
    _ = await (one, two)
    #expect(f.neon.requests.count == 1)
    #expect(f.keeper.session == .init(cookies: [cookie: "s2"], jwt: fresh, email: "a@example.com", founder: true))
    // Fresh now, so nothing more is asked.
    await f.account.refresh()
    #expect(f.neon.requests.count == 1)
  }

  @Test func offlineKeepsTheSession() async {
    let held = AccountSession(cookies: [cookie: "s1"], jwt: jwt(-60), email: "a@example.com")
    let f = Fixture(session: held)
    await f.account.refresh()
    #expect(f.keeper.session == held)
  }

  @Test func anEndedSessionAsksToSignInAndNeverFallsBackToTheSharedKey() async {
    let old = jwt(-60)
    let f = Fixture(neon: ["GET get-session": [.init(body: "null")]],
      session: .init(cookies: [cookie: "s1"], jwt: old, email: "a@example.com"))
    await f.account.refresh()
    #expect(f.account.step == .lapsed(email: "a@example.com"))
    #expect(TokenProvider.resolve(account: f.keeper.session?.jwt, pasted: "", bundled: "phone-key") == old)
  }

  @Test func aSignInBeatsThePastedAndSharedKeys() {
    #expect(TokenProvider.resolve(account: "mine", pasted: "pasted", bundled: "phone-key") == "mine")
    #expect(TokenProvider.resolve(account: nil, pasted: "", bundled: "phone-key") == "phone-key")
  }

  @Test func deletingTheAccountSignsOutOnlyOnceTheServerAgrees() async throws {
    let f = Fixture(neon: ["POST sign-out": [.init()]],
      api: ["DELETE me": [.init(status: 403), .init(status: 204)]],
      session: .init(cookies: [cookie: "s1"], jwt: jwt(900), email: "a@example.com"))
    await #expect(throws: AccountError.refused(403)) { try await f.account.deleteAccount() }
    #expect(f.keeper.session != nil)
    try await f.account.deleteAccount()
    #expect(f.keeper.session == nil && f.account.step == .signedOut)
  }

  @Test func aWebSignInTradesItsVerifierForASession() async throws {
    let f = Fixture(neon: [
      "POST social": [.init(body: #"{"url":"https://auth.example/go"}"#,
        headers: ["Set-Cookie": "challenge=c1; Path=/"])],
      "GET get-session": [.init(body: user, headers: [
        "set-auth-jwt": jwt(900), "Set-Cookie": "\(cookie)=s1; Path=/",
      ])],
    ], api: ["GET me": [.init(body: #"{"ageConfirmed":true,"minAge":18,"founder":true}"#)]])
    let auth = try #require(f.account.auth)
    let (page, cookies) = try await auth.begin("apple", callback: try #require(f.account.callback))
    #expect(page.absoluteString == "https://auth.example/go")
    try await f.account.finish(URL(string: "hex://signed-in?neon_auth_session_verifier=v1")!, cookies: cookies)
    let exchange = try #require(f.neon.requests.last)
    #expect(exchange.url?.query == "neon_auth_session_verifier=v1")
    #expect(exchange.value(forHTTPHeaderField: "Cookie") == "challenge=c1")
    #expect(f.account.step == .signedIn(email: "a@example.com", founder: true))
    await #expect(throws: AccountError.unavailable) {
      try await f.account.finish(URL(string: "hex://signed-in")!, cookies: cookies)
    }
  }

  @Test func onlyNamedProvidersShow() {
    #expect(PhoneAccount.providers("") == [])
    #expect(PhoneAccount.providers("$(HEX_SIGN_IN_PROVIDERS)") == [])
    #expect(PhoneAccount.providers("google, apple") == ["google", "apple"])
  }
}
