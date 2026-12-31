import Foundation
import Networking
import Observation

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif
#if canImport(Security)
  import Security
#endif

/// A signed-in customer on this phone. The cookies are the Neon Auth session (7 days,
/// renewed by use); `jwt` is what our API accepts, for 15 minutes at a time.
struct AccountSession: Codable, Equatable, Sendable {
  var cookies: [String: String]
  var jwt: String
  var email: String
  /// The founder's account can't be deleted from here.
  var founder = false
  /// Neon ended the session: the person signs in again. Kept, not cleared, so their scans
  /// never fall back to the key every copy of the app shares.
  var lapsed = false

  var hosted: Bool?
  var guestAtSignIn: Bool?
  var profile: PhoneProfile?
  var pending: PendingPrivacy?
  var privacy: PhonePrivacy?

  var usableToken: String { lapsed || pending?.blocked == true ? "" : jwt }
  var allowsRecording: Bool {
    !usableToken.isEmpty && profile?.organization.canScan != false &&
      (pending == nil || privacy?.recording == true)
  }
  var allowsProvider: Bool {
    !usableToken.isEmpty && (pending == nil || privacy?.provider?.enabled == true)
  }

  struct Principal: Decodable, Equatable {
    let sub: String
    let iss: String?
    static func == (lhs: Self, rhs: Self) -> Bool {
      lhs.iss == rhs.iss && lhs.sub.utf8.elementsEqual(rhs.sub.utf8)
    }
    var scope: String { UploadDiff.digest(Data(((iss ?? "") + "\n" + sub).utf8)) }
  }
  var principal: Principal? {
    guard let data = Self.payload(jwt), let claims = try? JSONDecoder().decode(Principal.self, from: data),
      !claims.sub.isEmpty else { return nil }
    return claims
  }
  var scope: String {
    if let profile { return profile.id.uuidString + "/" + profile.organization.id.uuidString }
    return legacyScope
  }
  var legacyScope: String {
    principal?.scope ?? UploadDiff.digest(Data(email.lowercased().utf8))
  }

  /// The migration imports the same subject under the website origin. Only a
  /// hosted sign-in accepted by the profile endpoint may open its former folder.
  func importedScope(auth: URL?, web: URL?) -> String? {
    func origin(_ url: URL?) -> String? {
      guard let url, var parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
        parts.scheme == "https", parts.host != nil, parts.user == nil, parts.password == nil else { return nil }
      parts.path = ""
      parts.query = nil
      parts.fragment = nil
      if parts.port == 443 { parts.port = nil }
      return parts.string
    }
    guard hosted == true, profile != nil, let principal, let old = origin(auth), let next = origin(web),
      old != next, principal.iss == next else { return nil }
    return Principal(sub: principal.sub, iss: old).scope
  }

  var expires: Date { Self.expiry(jwt) ?? .distantPast }

  static func expiry(_ jwt: String) -> Date? {
    struct Claims: Decodable { let exp: Double }
    return payload(jwt).flatMap { try? JSONDecoder().decode(Claims.self, from: $0) }
      .map { Date(timeIntervalSince1970: $0.exp) }
  }

  private static func payload(_ jwt: String) -> Data? {
    let parts = jwt.split(separator: ".")
    guard parts.count == 3 else { return nil }
    var body = parts[1].replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    body += String(repeating: "=", count: (4 - body.count % 4) % 4)
    return Data(base64Encoded: body)
  }
}

enum AccountError: Error, Equatable {
  /// The code was wrong or has expired.
  case code
  case web, fresh
  case tooMany
  case refused(Int)
  case unavailable
}

/// Neon Auth over plain requests, the way its web client talks to it.
struct NeonAuth: Sendable {
  let base: URL
  /// Neon answers only origins it trusts: our website's.
  let origin: String
  var transport: any APITransport = CookielessTransport()
  var hosted = false

  func service(web: URL) async throws -> NeonAuth {
    struct Challenge: Decodable { let required: Bool }
    let site = NeonAuth(base: web.appendingPathComponent("auth"), origin: origin, transport: transport, hosted: true)
    let (data, response, _) = try await site.send(site.request(site.base.appendingPathComponent("challenge"),
      cookies: [:]), cookies: [:])
    if response.statusCode == 404 { return self }
    guard response.statusCode == 200 else { throw AccountError.refused(response.statusCode) }
    // An older site can answer unknown paths with the HTML shell.
    if response.mimeType == "text/html" { return self }
    _ = try JSONDecoder().decode(Challenge.self, from: data)
    return site
  }

  private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
      newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
      completionHandler(nil)
    }
  }

  /// Cookies are carried by hand, so the shared session never sends or stores them.
  struct CookielessTransport: APITransport {
    static let session: URLSession = {
      let config = URLSessionConfiguration.ephemeral
      config.httpShouldSetCookies = false
      config.httpCookieAcceptPolicy = .never
      config.timeoutIntervalForRequest = 30
      config.urlCache = nil
      return URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    }()
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
      let (data, response) = try await Self.session.data(for: request)
      guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
      return (data, http)
    }
  }

  func sendCode(_ email: String) async throws {
    _ = try await post("email-otp/send-verification-otp", ["email": email, "type": "sign-in"])
  }

  enum Admission { case challenge([String: String]), admitted(AccountSession) }

  func verify(_ email: String, code: String) async throws -> Admission {
    struct Answer: Decodable { let twoFactorRedirect: Bool? }
    let (body, cookies) = try await post("sign-in/email-otp", ["email": email, "otp": code])
    if hosted && (try? JSONDecoder().decode(Answer.self, from: body).twoFactorRedirect) == true {
      return .challenge(cookies)
    }
    guard let session = try await session(cookies) else { throw AccountError.unavailable }
    return .admitted(session)
  }

  func factor(_ code: String, backup: Bool, cookies: [String: String]) async throws -> AccountSession {
    let path = backup ? "two-factor/verify-backup-code" : "two-factor/verify-totp"
    let (_, kept) = try await post(path, ["code": code], cookies: cookies)
    guard let result = try await session(kept) else { throw AccountError.unavailable }
    return result
  }

  struct Security: Decodable {
    struct Device: Decodable, Identifiable { let id, name: String; let current: Bool }
    let person, org: UUID
    let sessions: [Device]
    let twoStep: Bool
  }

  func security(_ session: AccountSession, change: [String: String]? = nil) async throws -> Security? {
    try await securityReply(session, change: change).value
  }

  func securityReply(_ session: AccountSession, change: [String: String]?) async throws
    -> (value: Security?, cookies: [String: String]) {
    guard hosted, let profile = session.profile else { throw AccountError.unavailable }
    var req = request(base.appendingPathComponent("security"), cookies: session.cookies)
    req.setValue(profile.id.uuidString.lowercased(), forHTTPHeaderField: "X-Person")
    req.setValue(profile.organization.id.uuidString.lowercased(), forHTTPHeaderField: "X-Organization")
    if let change {
      req.httpMethod = "POST"
      req.setValue("application/json", forHTTPHeaderField: "Content-Type")
      req.httpBody = try JSONEncoder().encode(change)
    }
    let (data, response, cookies) = try await send(req, cookies: session.cookies)
    if response.statusCode == 401 { throw AccountError.fresh }
    if change != nil, response.statusCode == 204 { return (nil, cookies) }
    guard response.statusCode == 200 else { throw AccountError.refused(response.statusCode) }
    let result = try JSONDecoder().decode(Security.self, from: data)
    guard result.person == profile.id, result.org == profile.organization.id else { throw AccountError.unavailable }
    return (result, cookies)
  }

  /// The page to open for Google or Apple, and the cookies that finish it.
  func begin(_ provider: String, callback: URL) async throws -> (URL, [String: String]) {
    struct Answer: Decodable { let url: URL }
    let (data, cookies) = try await post("sign-in/social",
      ["provider": provider, "callbackURL": callback.absoluteString])
    guard let url = try? JSONDecoder().decode(Answer.self, from: data).url, url.scheme == "https"
    else { throw AccountError.unavailable }
    return (url, cookies)
  }

  /// A current token for these cookies, or nil when Neon has ended the session.
  func session(_ cookies: [String: String], verifier: String? = nil) async throws -> AccountSession? {
    struct Answer: Decodable {
      struct User: Decodable { let email: String }
      struct Session: Decodable { let token: String? }
      let session: Session?
      let user: User
    }
    struct Token: Decodable { let token: String }
    var url = base.appendingPathComponent("get-session")
    if let verifier {
      var parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
      parts?.queryItems = [URLQueryItem(name: "neon_auth_session_verifier", value: verifier)]
      guard let whole = parts?.url else { throw AccountError.unavailable }
      url = whole
    }
    let (data, response, kept) = try await send(request(url, cookies: cookies), cookies: cookies)
    if response.statusCode == 401 { return nil }
    guard response.statusCode == 200 else { throw AccountError.refused(response.statusCode) }
    guard let result = try JSONDecoder().decode(Answer?.self, from: data) else { return nil }
    var jwt = response.value(forHTTPHeaderField: "set-auth-jwt") ?? (hosted ? result.session?.token : nil) ?? ""
    if jwt.isEmpty && !hosted {
      let (body, _, _) = try await send(
        request(base.appendingPathComponent("token"), cookies: kept), cookies: kept)
      jwt = (try? JSONDecoder().decode(Token.self, from: body).token) ?? ""
    }
    guard AccountSession.expiry(jwt) != nil else { throw AccountError.unavailable }
    return AccountSession(cookies: kept, jwt: jwt, email: result.user.email, hosted: hosted ? true : nil)
  }

  func signOut(_ cookies: [String: String]) async throws {
    _ = try await post("sign-out", [:], cookies: cookies)
  }

  private func post(_ path: String, _ body: [String: String], cookies: [String: String] = [:])
    async throws -> (Data, [String: String])
  {
    var request = request(base.appendingPathComponent(path), cookies: cookies)
    request.httpMethod = "POST"
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    request.httpBody = try JSONEncoder().encode(body)
    let (data, response, kept) = try await send(request, cookies: cookies)
    switch response.statusCode {
    case 200, 204: return (data, kept)
    case 429: throw AccountError.tooMany
    case 400 where path == "sign-in/email-otp", 403 where path == "sign-in/email-otp":
      throw AccountError.code
    default: throw AccountError.refused(response.statusCode)
    }
  }

  private func request(_ url: URL, cookies: [String: String]) -> URLRequest {
    var request = URLRequest(url: url)
    request.httpShouldHandleCookies = false
    request.setValue(origin, forHTTPHeaderField: "Origin")
    if !cookies.isEmpty {
      request.setValue(cookies.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }
        .joined(separator: "; "), forHTTPHeaderField: "Cookie")
    }
    return request
  }

  private func send(_ request: URLRequest, cookies: [String: String])
    async throws -> (Data, HTTPURLResponse, [String: String])
  {
    let (data, response) = try await transport.data(for: request)
    var kept = cookies
    let headers = Dictionary(response.allHeaderFields.compactMap { key, value in
      (key as? String).map { ($0, "\(value)") }
    }, uniquingKeysWith: { $1 })
    for cookie in HTTPCookie.cookies(withResponseHeaderFields: headers, for: base) {
      let ended = cookie.value.isEmpty || cookie.expiresDate.map { $0 <= Date() } == true
      kept[cookie.name] = ended ? nil : cookie.value
    }
    return (data, response, kept)
  }
}

protocol AccountSessionStore: Sendable {
  func read() -> AccountSession?
  func write(_ session: AccountSession?) throws
}

private struct Revocation: Codable, Equatable {
  let cookies: [String: String]
  let hosted: Bool
}

struct KeychainAccountStore: AccountSessionStore {
  var name = "session"

  func read() -> AccountSession? { load(AccountSession.self) }
  func write(_ session: AccountSession?) throws { try save(session) }

  fileprivate func load<T: Decodable>(_ type: T.Type) -> T? {
    #if canImport(Security)
      var query = item
      query[kSecReturnData as String] = true
      query[kSecMatchLimit as String] = kSecMatchLimitOne
      var result: CFTypeRef?
      guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
        let data = result as? Data else { return nil }
      return try? JSONDecoder().decode(type, from: data)
    #else
      return nil
    #endif
  }
  fileprivate func save<T: Encodable>(_ session: T?) throws {
    #if canImport(Security)
      guard let session else {
        let status = SecItemDelete(item as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
          throw APICredentials.CredentialError.keychain(status)
        }
        return
      }
      let attributes: [String: Any] = [
        kSecValueData as String: try JSONEncoder().encode(session),
        kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
      ]
      var status = SecItemUpdate(item as CFDictionary, attributes as CFDictionary)
      if status == errSecItemNotFound {
        status = SecItemAdd(item.merging(attributes) { _, new in new } as CFDictionary, nil)
      }
      guard status == errSecSuccess else { throw APICredentials.CredentialError.keychain(status) }
    #endif
  }
  #if canImport(Security)
    private var item: [String: Any] {
      [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "hex.account", kSecAttrAccount as String: name,
      ]
    }
  #endif
}

/// The session every request reads, from any thread. Signed in, its token replaces the
/// shared phone key.
final class AccountKeeper: @unchecked Sendable {
  static let shared = AccountKeeper(
    store: KeychainAccountStore(), enabled: !LaunchMode.current.isUITest)
  private let store: any AccountSessionStore
  private let enabled: Bool
  private let lock = NSLock()
  private var loaded = false
  private var held: AccountSession?
  init(store: any AccountSessionStore, enabled: Bool = true) {
    self.store = store
    self.enabled = enabled
  }

  /// The Keychain is closed until the first unlock after a restart, so an empty read there
  /// is asked again.
  var session: AccountSession? {
    lock.withLock {
      if !loaded, enabled {
        held = store.read()
        loaded = held != nil
      }
      return held
    }
  }
  var scope: String { session?.scope ?? "Guest" }

  func token(for scope: String) -> String {
    let current = session
    guard scope == (current?.scope ?? "Guest") else { return "" }
    return current?.usableToken ?? APICredentials.deviceToken
  }

  func set(_ session: AccountSession?) throws {
    try lock.withLock {
      if enabled { try store.write(session) }
      held = session
      loaded = true
    }
  }
}

/// Sign-in state for Settings, and the refresh that keeps uploads authorised.
@MainActor @Observable final class PhoneAccount {
  static let shared: PhoneAccount = {
    #if DEBUG
      if let fixture = PhoneAccount.fixture() { return fixture }
    #endif
    return PhoneAccount(keeper: .shared, configuration: ServiceConfiguration(defaults: .standard),
      discover: !LaunchMode.current.isUITest)
  }()

  enum Step: Equatable {
    case signedOut
    case code(email: String)
    /// Signed in to Neon, but nothing reaches our API until they say they are old enough.
    case age(AccountSession, minimum: Int)
    case signedIn(email: String, founder: Bool)
    case lapsed(email: String)
  }
  private(set) var step: Step

  @ObservationIgnored private let keeper: AccountKeeper
  @ObservationIgnored private let api: URL?
  @ObservationIgnored private let transport: any APITransport
  @ObservationIgnored private let now: @Sendable () -> Date
  @ObservationIgnored private var refreshing: Task<Void, Never>?
  @ObservationIgnored private var discoveredService: NeonAuth?
  @ObservationIgnored private var legacyOnly = false
  private(set) var guestVersion: String?
  private(set) var hasGuestRecordings = false
  private(set) var guestOffer: RecordingHomes.GuestList?
  private(set) var signOutFailed = false
  private(set) var challenged = false
  private(set) var profile: PhoneProfile?
  private(set) var pending: PendingPrivacy?
  private(set) var privacy: PhonePrivacy?
  private(set) var scope: String
  var canScan: Bool {
    if case .lapsed = step { return false }
    return pending?.blocked != true && profile?.organization.canScan != false
  }
  @ObservationIgnored private var generation = UUID()
  @ObservationIgnored private var checkAfterAge = false
  @ObservationIgnored private var challenge: [String: String]?
  @ObservationIgnored private let previousAuth: URL?
  @ObservationIgnored private let homes: RecordingHomes?
  @ObservationIgnored private let discover: Bool
  @ObservationIgnored private let outbox: KeychainAccountStore?
  @ObservationIgnored private var waiting: [Revocation]
  @ObservationIgnored private var ending = false
  @ObservationIgnored private let legacy: NeonAuth?
  private(set) var auth: NeonAuth?
  let web: URL?
  @ObservationIgnored let callback: URL?

  init(keeper: AccountKeeper, configuration: ServiceConfiguration, auth: NeonAuth? = nil,
    transport: any APITransport = NeonAuth.CookielessTransport(), now: @escaping @Sendable () -> Date = Date.init,
    discover: Bool = false, homes: RecordingHomes? = nil)
  {
    let outbox = keeper === AccountKeeper.shared && !LaunchMode.current.isUITest
      ? KeychainAccountStore(name: "revocations") : nil
    self.outbox = outbox
    waiting = outbox?.load([Revocation].self) ?? []
    self.keeper = keeper
    self.discover = discover
    previousAuth = configuration.authBaseURL
    self.homes = homes ?? (keeper === AccountKeeper.shared || LaunchMode.current.isUITest ? LaunchMode.current.homes : nil)
    web = configuration.webBaseURL
    let saved = keeper.session
    profile = saved?.profile
    pending = saved?.pending
    privacy = saved?.privacy
    scope = keeper.scope
    api = configuration.apiRoot?.appendingPathComponent("me")
    self.transport = transport
    self.now = now
    callback = configuration.webBaseURL?.appendingPathComponent("signed-in.html")
    if let auth {
      legacy = auth
    } else if let base = configuration.authBaseURL, let web = configuration.webBaseURL,
      let scheme = web.scheme, let host = web.host {
      legacy = NeonAuth(base: base, origin: "\(scheme)://\(host)")
    } else {
      legacy = nil
    }
    self.auth = legacy
    if saved?.hosted == true, let web, let legacy {
      self.auth = NeonAuth(base: web.appendingPathComponent("auth"), origin: legacy.origin,
        transport: legacy.transport, hosted: true)
    }
    step = Self.step(saved)
  }

  /// "google", "apple": named in the build only once Neon holds their keys.
  nonisolated static func providers(_ list: String?) -> [String] {
    (list ?? "").split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
      .filter { ["google", "apple"].contains($0) }
  }

  private static func step(_ session: AccountSession?) -> Step {
    guard let session else { return .signedOut }
    return session.lapsed ? .lapsed(email: session.email)
      : .signedIn(email: session.email, founder: session.founder)
  }

  func sendCode(_ email: String) async throws {
    let attempt = UUID()
    generation = attempt
    guard let legacy else { throw AccountError.unavailable }
    let service: NeonAuth
    if let discoveredService { service = discoveredService }
    else if discover, let web {
      service = try await legacy.service(web: web)
      discoveredService = service
    } else { service = legacy }
    let email = email.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    try await service.sendCode(email)
    guard generation == attempt else { throw CancellationError() }
    auth = service
    challenge = nil
    challenged = false
    step = .code(email: email)
  }

  func verify(_ code: String) async throws {
    guard let auth, !challenged, case .code(let email) = step else { throw AccountError.unavailable }
    let attempt = generation
    let result = try await auth.verify(email, code: code.filter(\.isNumber))
    guard attempt == generation else { throw CancellationError() }
    switch result {
    case .challenge(let cookies):
      challenge = cookies
      challenged = true
    case .admitted(let session): try await admit(session)
    }
  }

  func factor(_ code: String, backup: Bool) async throws {
    guard let challenge, let auth else { throw AccountError.unavailable }
    let attempt = generation
    let result = try await auth.factor(code, backup: backup, cookies: challenge)
    guard attempt == generation else { throw CancellationError() }
    self.challenge = nil
    challenged = false
    try await admit(result)
  }

  /// Ends a Google or Apple sign-in, from the address the website sent back.
  func finish(_ returned: URL, cookies: [String: String]) async throws {
    let attempt = generation
    let items = URLComponents(url: returned, resolvingAgainstBaseURL: false)?.queryItems
    guard let auth, let verifier = items?.first(where: { $0.name == "neon_auth_session_verifier" })?.value,
      let session = try await auth.session(cookies, verifier: verifier)
    else { throw AccountError.unavailable }
    guard attempt == generation else { throw CancellationError() }
    try await admit(session)
  }

  func confirmAge() async throws {
    guard case .age(var session, _) = step else { return }
    let attempt = generation
    let me = try await me(session.jwt, method: "POST", path: "age", body: ["confirmed": true])
    guard me.ageConfirmed, attempt == generation else { throw AccountError.unavailable }
    if checkAfterAge { session.pending = try await portal(session).pending() }
    session.founder = me.founder ?? false
    try await publish(session, attempt: attempt)
  }

  /// Back to the start. Also the "No" to the age question.
  func signOut() async {
    // Cancelling a replacement code form leaves the saved, expired identity intact.
    if case .code = step, let saved = keeper.session, saved.lapsed {
      generation = UUID()
      challenge = nil
      challenged = false
      step = Self.step(saved)
      return
    }
    var cookies = keeper.session?.cookies
    if case .age(let session, _) = step { cookies = session.cookies }
    generation = UUID()
    refreshing?.cancel()
    if let cookies, !cookies.isEmpty {
      let item = Revocation(cookies: cookies, hosted: auth?.hosted == true)
      if !waiting.contains(item) { waiting.append(item) }
      try? outbox?.save(waiting)
    }
    let base = LaunchMode.current.captureRoot.deletingLastPathComponent()
    do { try keep(nil) } catch { signOutFailed = true; return }
    signOutFailed = false
    challenged = false
    challenge = nil
    auth = legacy
    if keeper === AccountKeeper.shared {
      await GalleryPreviews.shared.clear()
      if let cache = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first {
        await Task.detached(priority: .utility) {
          AccountCache.clear(base: base, cache: cache)
        }.value
      }
      URLCache.shared.removeAllCachedResponses()
    }
    await revoke()
  }

  /// Sign out locally even offline. Only the original cookies go back to their issuer.
  private func revoke() async {
    guard !ending, let legacy else { return }
    ending = true
    defer { ending = false }
    for item in waiting {
      var service = legacy
      if item.hosted {
        guard let web else { continue }
        service = NeonAuth(base: web.appendingPathComponent("auth"), origin: legacy.origin,
          transport: legacy.transport, hosted: true)
      }
      do { try await service.signOut(item.cookies) }
      catch AccountError.refused(401) { /* Already ended. */ }
      catch { continue }
      waiting.removeAll { $0 == item }
      try? outbox?.save(waiting.isEmpty ? nil : waiting)
    }
  }

  func deleteAccount() async throws {
    // Keep the status-based contract for callers of the original deletion API.
    guard try await remove([], reportFreshness: false).isEmpty else { throw AccountError.refused(409) }
  }

  func remove(_ choices: [[String: String]], reportFreshness: Bool = true) async throws -> [ExitTeam] {
    let attempt = generation
    await refresh()
    guard attempt == generation, let session = keeper.session, !session.founder,
      !session.usableToken.isEmpty else { throw AccountError.unavailable }
    let client = try portal(session, organization: session.profile?.homeOrganizationId)
    let teams = try await client.delete(choices, rights: session.pending != nil, reportFreshness: reportFreshness)
    guard attempt == generation else { throw CancellationError() }
    if teams.isEmpty { await signOut() }
    return teams
  }

  /// Renews the token when it has under five minutes left. Offline, the old one stays.
  func refresh(force: Bool = false) async {
    if !waiting.isEmpty { await revoke() }
    if let refreshing { return await refreshing.value }
    guard let auth, let session = keeper.session, !session.lapsed,
      force || session.expires.timeIntervalSince(now()) < 5 * 60 else { return }
    let work = Task {
      let answer: AccountSession?
      // Throws when offline or Neon is down; nil only when Neon says the session is over.
      do { answer = try await auth.session(session.cookies) } catch { return }
      // A sign-out or another sign-in meanwhile wins.
      guard self.keeper.session == session else { return }
      var next = session
      if let answer, let identity = session.principal, answer.principal == identity {
        next = answer
      } else {
        next.lapsed = true
      }
      next.guestAtSignIn = session.guestAtSignIn
      next.profile = session.profile
      next.pending = session.pending
      next.privacy = session.privacy
      next.founder = session.founder
      try? self.keep(next)
    }
    refreshing = work
    await work.value
    refreshing = nil
  }

  private struct Me: Decodable {
    let ageConfirmed: Bool
    let minAge: Int
    let founder: Bool?
  }

  private func me(_ jwt: String, method: String = "GET", path: String? = nil,
    body: [String: Bool]? = nil) async throws -> Me
  {
    guard let api else { throw AccountError.unavailable }
    var request = SceneHTTP.request(path.map(api.appendingPathComponent) ?? api, token: jwt, method: method)
    if let body { request.httpBody = try JSONEncoder().encode(body) }
    let (data, response) = try await transport.data(for: request)
    if response.statusCode == 429 { throw AccountError.tooMany }
    guard response.statusCode == 200 else { throw AccountError.refused(response.statusCode) }
    return try JSONDecoder().decode(Me.self, from: data)
  }

  private func portal(_ session: AccountSession, organization: UUID? = nil) throws -> AccountPortal {
    guard let api, !session.lapsed else { throw AccountError.unavailable }
    return AccountPortal(api: api.deletingLastPathComponent(), jwt: session.jwt,
      organization: organization, transport: transport)
  }

  func client() throws -> AccountPortal {
    guard let session = keeper.session, !session.usableToken.isEmpty, let profile = session.profile
    else { throw AccountError.unavailable }
    return try portal(session, organization: profile.organization.id)
  }

  func security(change: [String: String]? = nil) async throws -> NeonAuth.Security? {
    guard let session = keeper.session, !session.usableToken.isEmpty, let auth else {
      throw AccountError.unavailable
    }
    let reply = try await auth.securityReply(session, change: change)
    guard var current = keeper.session, current.scope == session.scope,
      current.principal == session.principal, !current.lapsed, current.cookies == session.cookies
    else { throw CancellationError() }
    if change?["type"] == "password" {
      // Commit the replacement before contacting the issuer again, even if the phone goes offline.
      current.cookies = reply.cookies
      try keep(current)
      if let refreshing { await refreshing.value }
      await refresh(force: true)
      guard keeper.session?.lapsed == false else { throw AccountError.fresh }
    }
    return reply.value
  }

  func resolvePending() async throws {
    guard let pending, pending.blocked, let session = keeper.session else { throw AccountError.unavailable }
    let api = try portal(session)
    if pending.deletionAt != nil { try await api.cancel() }
    else { try await api.agree(pending.terms) }
    guard keeper.session == session else { throw CancellationError() }
    try await admit(session)
  }

  private func recording() -> Bool {
    RoomActivity.shared.recording || RecordingDirectories.shared.hasActive
  }

  private func checkAdmission(_ attempt: UUID) throws {
    guard !recording(), attempt == generation, !Task.isCancelled else { throw CancellationError() }
  }

  /// Started independently of the gallery and uploader. A missing capability route
  /// says nothing about the independent organization and sign-in switches.
  func discoverServices() async {
    guard discover, let api, !recording() else { return }
    let guest = GuestConsent.shared
    try? await guest.refresh(api: api.deletingLastPathComponent(), transport: transport)
    if !recording() { guestVersion = guest.version }
    if discoveredService == nil, let legacy, let web {
      discoveredService = try? await legacy.service(web: web)
    }
  }

  func reload(selecting organization: UUID? = nil) async throws {
    guard !recording(), discover, let session = keeper.session, !session.lapsed else { return }
    if legacyOnly && session.profile == nil && session.pending == nil { return }
    try await admit(session, selecting: organization ?? session.profile?.organization.id)
  }

  private func admit(_ incoming: AccountSession, selecting organization: UUID? = nil) async throws {
    let attempt = UUID()
    generation = attempt
    var session = incoming
    var needsAge = false
    if discover {
      do { session.pending = try await portal(session).pending() }
      catch AccountError.refused(403) { needsAge = true }
      if session.pending?.deletionAt != nil {
        try checkAdmission(attempt)
        session.profile = nil
        session.privacy = nil
        try await install(session, attempt: attempt)
        return
      }
    }
    let me = try await me(session.jwt)
    try checkAdmission(attempt)
    guard me.ageConfirmed else {
      if keeper.session != nil {
        if needsAge || session.pending != nil {
          try await install(nil, attempt: attempt)
        } else if keeper.session?.lapsed != true { try keep(nil) }
      }
      checkAfterAge = needsAge
      step = .age(session, minimum: me.minAge)
      return
    }
    guard !needsAge else { throw AccountError.refused(403) }
    session.founder = me.founder ?? false
    try await publish(session, attempt: attempt, selecting: organization)
  }

  private func publish(_ incoming: AccountSession, attempt: UUID, selecting organization: UUID? = nil) async throws {
    var session = incoming
    if discover && session.pending?.blocked != true {
      let result = try await portal(session, organization: organization).profile()
      if let organization, result?.organization.id != organization { throw AccountError.unavailable }
      if let previous = session.profile, result?.id != previous.id { throw AccountError.unavailable }
      session.profile = result
      legacyOnly = result == nil && session.pending == nil
      if session.pending != nil {
        guard let result else { throw AccountError.unavailable }
        session.privacy = try await portal(session, organization: result.organization.id).privacy()
      } else { session.privacy = nil }
    }
    try await install(session, attempt: attempt)
  }

  private func install(_ session: AccountSession?, attempt: UUID) async throws {
    try checkAdmission(attempt)
    var session = session
    if session?.pending?.blocked == true, keeper.session == nil { session?.guestAtSignIn = true }
    if session?.profile != nil { session?.guestAtSignIn = nil }
    let replacing = session?.principal != keeper.session?.principal
    let protectPrevious = replacing && keeper.session != nil && session?.profile == nil
    let pending = session == nil || session?.pending?.blocked == true || protectPrevious
    let needsHome = session?.profile != nil &&
      (replacing || keeper.session?.profile == nil || keeper.session?.lapsed == true)
    if let homes, pending || needsHome {
      if keeper === AccountKeeper.shared { await CaptureUploadQueue.shared.prepareMove() }
      defer { if keeper === AccountKeeper.shared { CaptureUploadQueue.shared.finishMove() } }
      try checkAdmission(attempt)
      if pending {
        try homes.fileReleased(previous: keeper.session)
      } else if let session {
        let imported = session.importedScope(auth: previousAuth, web: web)
        try homes.activate(previous: keeper.session, current: session, imported: imported)
      }
      try keep(session)
      return
    }
    try keep(session)
  }

  private func keep(_ session: AccountSession?) throws {
    let previous = scope
    let wasLapsed = keeper.session?.lapsed == true
    try keeper.set(session)
    if previous != keeper.scope || session?.lapsed == true {
      guestOffer = nil
      hasGuestRecordings = false
    }
    if keeper === AccountKeeper.shared && previous != keeper.scope {
      AccountCache.clearPlaces()
      RoomActivity.shared.begin(nil)
      CaptureUploadQueue.shared.leaveAccount()
    }
    profile = session?.profile
    pending = session?.pending
    privacy = session?.privacy
    scope = keeper.scope
    step = Self.step(session)
    if previous != scope || wasLapsed { showGuestRecordings(automatic: true) }
  }
}

extension PhoneAccount {
  func change(_ kind: ConsentKind, enabled: Bool) async throws {
    guard let current = keeper.session, let choice = current.privacy?.choice(kind),
      !choice.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
      throw AccountError.unavailable
    }
    let client = try client()
    try await client.choose(kind, enabled: enabled, version: current.privacy?.versions?[kind.rawValue])
    guard keeper.session == current else { throw CancellationError() }
    var next = current
    next.privacy = try await client.privacy()
    guard keeper.session == current else { throw CancellationError() }
    try keep(next)
  }

  func download(_ part: UUID) async throws -> URL {
    guard let current = keeper.session, let job = current.privacy?.export else {
      throw AccountError.unavailable
    }
    let request = try client().download(part, job: job)
    let (file, response) = try await NeonAuth.CookielessTransport.session.download(for: request)
    defer { try? FileManager.default.removeItem(at: file) }
    guard let http = response as? HTTPURLResponse, http.statusCode == 200,
      http.mimeType == "application/zip", keeper.session == current else { throw AccountError.unavailable }
    let folder = LaunchMode.current.captureRoot.deletingLastPathComponent().appendingPathComponent("Exports")
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let result = folder.appendingPathComponent("Teloverse-" + UUID().uuidString + ".zip")
    try FileManager.default.moveItem(at: file, to: result)
    return result
  }

  var webDeletion: URL? {
    guard web?.scheme == "https" else { return nil }
    return web?.appendingPathComponent("scene.html").appending(queryItems: [URLQueryItem(name: "account", value: "privacy")])
  }
}

extension PhoneAccount {
  func showGuestRecordings(automatic: Bool) {
    guard let homes, profile != nil, keeper.session?.lapsed == false, pending?.blocked != true,
      !recording(), let list = try? homes.guestList() else { return }
    hasGuestRecordings = !list.ids.isEmpty
    guard hasGuestRecordings else { guestOffer = nil; return }
    if !automatic || list.ask { guestOffer = list }
  }

  func decideGuests(add: Bool, offer list: RecordingHomes.GuestList) async throws {
    guard let homes, let current = keeper.session, guestOffer?.presentation == list.presentation,
      !recording() else { throw AccountError.unavailable }
    let queue = CaptureUploadQueue.shared
    if add, keeper === AccountKeeper.shared { await queue.prepareMove() }
    defer { if add, keeper === AccountKeeper.shared { queue.finishMove() } }
    guard keeper.session == current, guestOffer?.presentation == list.presentation,
      !recording() else { throw CancellationError() }
    try homes.decide(list, add: add, session: current)
    guestOffer = nil
    hasGuestRecordings = !add || list.available.count < list.ids.count
    if add, let profile = current.profile, profile.homeOrganizationId != profile.organization.id {
      try await reload(selecting: profile.homeOrganizationId)
    }
  }
}
