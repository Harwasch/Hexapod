import Foundation
import Testing

@testable import AppSupport

@Test func scanConsentIsAskedOnceAndAgainForANewVersion() throws {
  let defaults = try #require(UserDefaults(suiteName: "consent-\(UUID().uuidString)"))
  #expect(!ScanConsent.accepted(in: defaults))
  ScanConsent.accept(in: defaults, at: Date(timeIntervalSince1970: 1_800_000_000))
  #expect(ScanConsent.accepted(in: defaults))
  #expect(defaults.double(forKey: ScanConsent.dateKey) == 1_800_000_000)
  defaults.set(ScanConsent.version - 1, forKey: ScanConsent.key)
  #expect(!ScanConsent.accepted(in: defaults))
}

@Test func legalLinksLiveOnTheWebApp() {
  let web = URL(string: "https://example.com")
  #expect(LegalLinks.privacy(web)?.absoluteString == "https://example.com/privacy")
  #expect(LegalLinks.terms(web)?.absoluteString == "https://example.com/terms")
  #expect(LegalLinks.report(web)?.absoluteString == "https://example.com/report")
  #expect(LegalLinks.privacy(nil) == nil)
}
