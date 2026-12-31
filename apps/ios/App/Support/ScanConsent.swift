import Foundation

/// Legal pack B4: ask once, before the first scan, what a scan records and where it goes.
/// Raising `version` asks again (for example when the terms change).
enum ScanConsent {
  static let version = 1
  static let key = "hex.consent.scan"
  static let dateKey = "hex.consent.scan.at"

  static func accepted(in defaults: UserDefaults = .standard) -> Bool {
    // Fixture UI tests skip the question unless a test asks for it.
    if LaunchMode.current.isUITest && !ProcessInfo.processInfo.arguments.contains("-uiTestAskConsent") {
      return true
    }
    if AccountKeeper.shared.session == nil, GuestConsent.shared.version != nil {
      return GuestConsent.shared.accepted
    }
    return allowed(AccountKeeper.shared.session, local: defaults.integer(forKey: key) >= version)
  }

  static func allowed(_ session: AccountSession?, local: Bool) -> Bool {
    guard let session else { return local }
    return session.allowsRecording && (session.pending != nil || local)
  }

  static func accept(in defaults: UserDefaults = .standard, at date: Date = Date()) {
    defaults.set(version, forKey: key)
    defaults.set(date.timeIntervalSince1970, forKey: dateKey)
  }
}

/// Legal pages served by the web app. The final text is drafted outside the app.
enum LegalLinks {
  static func url(_ path: String, web: URL?) -> URL? { web?.appendingPathComponent(path) }
  static func privacy(_ web: URL?) -> URL? { url("privacy", web: web) }
  static func terms(_ web: URL?) -> URL? { url("terms", web: web) }
  static func report(_ web: URL?) -> URL? { url("report", web: web) }
}
