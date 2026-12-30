import Foundation
import SwiftUI

@MainActor struct ScanConsentSheet: View {
  let agree: () -> Void
  let decline: () -> Void
  private var web: URL? { ServiceConfiguration(defaults: .standard).webBaseURL }

  var body: some View {
    VStack(alignment: .leading, spacing: 18) {
      Text("Before you scan").placeTitle(.title)
      item("camera.viewfinder", "Video, depth and photos of what you scan")
      item("location", "Where you scanned")
      item("icloud.and.arrow.up", "Uploaded to build your 3D model")
      item("person.2", "Only scan people and private places with permission")
      HStack(spacing: 18) {
        if let url = LegalLinks.privacy(web) { Link("Privacy", destination: url) }
        if let url = LegalLinks.terms(web) { Link("Terms", destination: url) }
      }.font(.instrument(.body)).foregroundStyle(HexStyle.ink)
      Spacer(minLength: 0)
      Button(action: agree) {
        Text("Agree and scan").font(.instrument(.label, strong: true)).frame(maxWidth: .infinity, minHeight: 56)
          .foregroundStyle(HexStyle.bg)
          .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.large))
      }.accessibilityIdentifier("consent.agree")
      Button(action: decline) {
        Text("Not now").font(.instrument(.label, strong: true)).frame(maxWidth: .infinity, minHeight: 44)
      }.accessibilityIdentifier("consent.decline")
    }
    .padding(24).foregroundStyle(HexStyle.ink).buttonStyle(.plain)
    .background(HexStyle.bg.ignoresSafeArea())
    .presentationDetents([.large]).interactiveDismissDisabled()
    .preferredColorScheme(.dark)
    .accessibilityElement(children: .contain).accessibilityIdentifier("consent.screen")
  }

  private func item(_ symbol: String, _ text: String) -> some View {
    HStack(spacing: 14) {
      Image(systemName: symbol).font(.system(size: 18, weight: .medium)).foregroundStyle(HexStyle.ink)
        .frame(width: 28)
      Text(text).font(.instrument(.label, strong: true))
    }
  }
}
