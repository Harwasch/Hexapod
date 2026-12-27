import Foundation
import SwiftUI

@MainActor struct ScanConsentSheet: View {
  let agree: () -> Void
  let decline: () -> Void
  private var web: URL? { ServiceConfiguration(defaults: .standard).webBaseURL }

  var body: some View {
    VStack(alignment: .leading, spacing: 18) {
      Text("Before you scan").placeTitle(24)
      item("camera.viewfinder", "Video, depth and photos of what you scan")
      item("location", "Where you scanned")
      item("icloud.and.arrow.up", "Uploaded to WorldOps to build your 3D model")
      item("person.2", "Only scan people and private places with permission")
      HStack(spacing: 18) {
        if let url = LegalLinks.privacy(web) { Link("Privacy", destination: url) }
        if let url = LegalLinks.terms(web) { Link("Terms", destination: url) }
      }.font(.inter(15, .medium)).foregroundStyle(HexStyle.teal)
      Spacer(minLength: 0)
      Button(action: agree) {
        Text("Agree and scan").font(.inter(17, .semibold)).frame(maxWidth: .infinity, minHeight: 56)
          .foregroundStyle(HexStyle.background)
          .background(HexStyle.teal, in: RoundedRectangle(cornerRadius: 18))
      }.accessibilityIdentifier("consent.agree")
      Button(action: decline) {
        Text("Not now").font(.inter(16)).frame(maxWidth: .infinity, minHeight: 44)
      }.accessibilityIdentifier("consent.decline")
    }
    .padding(24).foregroundStyle(.white).buttonStyle(.plain)
    .background(HexStyle.background.ignoresSafeArea())
    .presentationDetents([.large]).interactiveDismissDisabled()
    .preferredColorScheme(.dark)
    .accessibilityElement(children: .contain).accessibilityIdentifier("consent.screen")
  }

  private func item(_ symbol: String, _ text: String) -> some View {
    HStack(spacing: 14) {
      Image(systemName: symbol).font(.system(size: 18, weight: .medium)).foregroundStyle(HexStyle.teal)
        .frame(width: 28)
      Text(text).font(.inter(16))
    }
  }
}
