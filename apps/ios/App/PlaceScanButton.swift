import SwiftUI

struct PlaceScanButton: View {
  var round = true
  let scan: () -> Void

  var body: some View {
    Button(action: scan) {
      if round {
        VStack(spacing: 1) {
          Image("PlaceScan").resizable().frame(width: 26, height: 26)
          Text("Scan").font(.instrument(.caption, strong: true))
        }.frame(minWidth: 68, minHeight: 68)
      } else {
        HStack(spacing: 9) {
          Image("PlaceScan").resizable().frame(width: 22, height: 22)
          Text("Scan").font(.instrument(.label, strong: true))
        }.padding(.horizontal, 28).frame(minHeight: 54)
      }
    }
    .buttonStyle(.plain).foregroundStyle(HexStyle.bg)
    .background(HexStyle.ink, in: Capsule()).contentShape(Capsule())
    .shadow(color: .black.opacity(0.5), radius: 11, y: 6)
    .accessibilityLabel("Scan")
    .accessibilityIdentifier(round ? "place.record" : "places.new")
  }
}
