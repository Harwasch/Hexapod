import SwiftUI

struct PlaceScanButton: View {
  let scan: () -> Void

  var body: some View {
    Button(action: scan) {
      Label("Scan", systemImage: "viewfinder")
        .font(.instrument(.label, strong: true))
        .frame(maxWidth: .infinity, minHeight: 64)
        .foregroundStyle(HexStyle.bg)
        .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.large))
    }
    .accessibilityIdentifier("place.record")
    .padding(.horizontal, 20).padding(.top, 12).padding(.bottom, 40)
  }
}
