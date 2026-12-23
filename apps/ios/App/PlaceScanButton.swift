import SwiftUI

struct PlaceScanButton: View {
  let scan: () -> Void

  var body: some View {
    Button(action: scan) {
      Label("Scan", systemImage: "viewfinder")
        .font(.inter(19, .semibold))
        .frame(maxWidth: .infinity, minHeight: 64)
        .foregroundStyle(HexStyle.background)
        .background(HexStyle.teal, in: RoundedRectangle(cornerRadius: 20))
    }
    .accessibilityIdentifier("place.record")
    .padding(.horizontal, 20).padding(.top, 12).padding(.bottom, 40)
  }
}
