import SwiftUI

struct ScanPlaceMenu: View {
  @Binding var improving: Bool

  var body: some View {
    Menu {
      Toggle("Keep improving", isOn: $improving)
    } label: {
      Image(systemName: "ellipsis").frame(width: 44, height: 44)
    }
    .accessibilityLabel("Place menu").accessibilityIdentifier("quality.placeMenu")
  }
}
