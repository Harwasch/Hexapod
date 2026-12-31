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

  var expires: Date { Self.expiry(jwt) ?? .distantPast }

  static func expiry(_ jwt: String) -> Date? {
    struct Claims: Decodable { let exp: Double }
    let parts = jwt.split(separator: ".")
    guard parts.count == 3 else { return nil }
    var body = parts[1].replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    body += String(repeating: "=", count: (4 - body.count % 4) % 4)
    return Data(base64Encoded: body).flatMap { try? JSONDecoder().decode(Claims.self, from: $0) }
      .map { Date(timeIntervalSince1970: $0.exp) }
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

  /// Cookies are carried by hand, so the shared session never sends or stores them.
  struct CookielessTransport: APITransport {
    private static let session: URLSession = {
      let config = URLSessionConfiguration.ephemeral
      config.httpShouldSetCookies = false
      config.httpCookieAcceptPolicy = .never
      config.timeoutIntervalForRequest = 30
      return URLSession(configuration: config)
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

  func verify(_ email: String, code: String) async throws -> AccountSession {
    let (_, cookies) = try await post("sign-in/email-otp", ["email": email, "otp": code])
    guard let session = try await session(cookies) else { throw AccountError.unavailable }
    return session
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
    guard let user = try JSONDecoder().decode(Answer?.self, from: data)?.user else { return nil }
    var jwt = response.value(forHTTPHeaderField: "set-auth-jwt") ?? ""
    if jwt.isEmpty {
      let (body, _, _) = try await send(
        request(base.appendingPathComponent("token"), cookies: kept), cookies: kept)
      jwt = (try? JSONDecoder().decode(Token.self, from: body).token) ?? ""
    }
    guard AccountSession.expiry(jwt) != nil else { throw AccountError.unavailable }
    return AccountSession(cookies: kept, jwt: jwt, email: user.email)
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
    case 200: return (data, kept)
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

struct KeychainAccountStore: AccountSessionStore {
  func read() -> AccountSession? {
    #if canImport(Security)
      var query = Self.item
      query[kSecReturnData as String] = true
      query[kSecMatchLimit as String] = kSecMatchLimitOne
      var result: CFTypeRef?
      guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
        let data = result as? Data else { return nil }
      return try? JSONDecoder().decode(AccountSession.self, from: data)
    #else
      return nil
    #endif
  }
  func write(_ session: AccountSession?) throws {
    #if canImport(Security)
      guard let session else {
        let status = SecItemDelete(Self.item as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
          throw APICredentials.CredentialError.keychain(status)
        }
        return
      }
      let attributes: [String: Any] = [
        kSecValueData as String: try JSONEncoder().encode(session),
        kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
      ]
      var status = SecItemUpdate(Self.item as CFDictionary, attributes as CFDictionary)
      if status == errSecItemNotFound {
        status = SecItemAdd(Self.item.merging(attributes) { _, new in new } as CFDictionary, nil)
      }
      guard status == errSecSuccess else { throw APICredentials.CredentialError.keychain(status) }
    #endif
  }
  #if canImport(Security)
    private static var item: [String: Any] {
      [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "hex.account", kSecAttrAccount as String: "session",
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
  static let shared = PhoneAccount(
    keeper: .shared, configuration: ServiceConfiguration(defaults: .standard))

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
  @ObservationIgnored let auth: NeonAuth?
  @ObservationIgnored let callback: URL?

  init(keeper: AccountKeeper, configuration: ServiceConfiguration, auth: NeonAuth? = nil,
    transport: any APITransport = URLSessionAPITransport(), now: @escaping @Sendable () -> Date = Date.init)
  {
    self.keeper = keeper
    api = configuration.apiRoot?.appendingPathComponent("me")
    self.transport = transport
    self.now = now
    callback = configuration.webBaseURL?.appendingPathComponent("signed-in.html")
    if let auth {
      self.auth = auth
    } else if let base = configuration.authBaseURL, let web = configuration.webBaseURL,
      let scheme = web.scheme, let host = web.host {
      self.auth = NeonAuth(base: base, origin: "\(scheme)://\(host)")
    } else {
      self.auth = nil
    }
    step = Self.step(keeper.session)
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
    guard let auth else { throw AccountError.unavailable }
    let email = email.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    try await auth.sendCode(email)
    step = .code(email: email)
  }

  func verify(_ code: String) async throws {
    guard let auth, case .code(let email) = step else { throw AccountError.unavailable }
    try await admit(auth.verify(email, code: code.filter(\.isNumber)))
  }

  /// Ends a Google or Apple sign-in, from the address the website sent back.
  func finish(_ returned: URL, cookies: [String: String]) async throws {
    let items = URLComponents(url: returned, resolvingAgainstBaseURL: false)?.queryItems
    guard let auth, let verifier = items?.first(where: { $0.name == "neon_auth_session_verifier" })?.value,
      let session = try await auth.session(cookies, verifier: verifier)
    else { throw AccountError.unavailable }
    try await admit(session)
  }

  func confirmAge() async throws {
    guard case .age(var session, _) = step else { return }
    let me = try await me(session.jwt, method: "POST", path: "age", body: ["confirmed": true])
    guard me.ageConfirmed else { throw AccountError.unavailable }
    session.founder = me.founder ?? false
    try keep(session)
  }

  /// Back to the start. Also the "No" to the age question.
  func signOut() async {
    var cookies = keeper.session?.cookies
    if case .age(let session, _) = step { cookies = session.cookies }
    refreshing?.cancel()
    try? keeper.set(nil)
    step = .signedOut
    // The phone has forgotten the session either way; this ends it at Neon too.
    if let auth, let cookies { try? await auth.signOut(cookies) }
  }

  func deleteAccount() async throws {
    await refresh()
    guard let api, let session = keeper.session, !session.lapsed else { throw AccountError.unavailable }
    let (_, response) = try await transport.data(
      for: SceneHTTP.request(api, token: session.jwt, method: "DELETE"))
    guard (200...299).contains(response.statusCode) else {
      throw AccountError.refused(response.statusCode)
    }
    await signOut()
  }

  /// Renews the token when it has under five minutes left. Offline, the old one stays.
  func refresh() async {
    if let refreshing { return await refreshing.value }
    guard let auth, let session = keeper.session, !session.lapsed,
      session.expires.timeIntervalSince(now()) < 5 * 60 else { return }
    let work = Task {
      let answer: AccountSession?
      // Throws when offline or Neon is down; nil only when Neon says the session is over.
      do { answer = try await auth.session(session.cookies) } catch { return }
      // A sign-out or another sign-in meanwhile wins.
      guard self.keeper.session == session else { return }
      var next = answer ?? session
      next.founder = session.founder
      next.lapsed = answer == nil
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

  private func admit(_ session: AccountSession) async throws {
    let me = try await me(session.jwt)
    guard me.ageConfirmed else {
      step = .age(session, minimum: me.minAge)
      return
    }
    var session = session
    session.founder = me.founder ?? false
    try keep(session)
  }

  private func keep(_ session: AccountSession) throws {
    try keeper.set(session)
    step = Self.step(session)
  }
}
