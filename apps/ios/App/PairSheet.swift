import SwiftUI
import VisionKit

/// Keep the code available for Retry when a link arrives during a scan.
@MainActor struct PairSheet: View {
  let busy: Bool
  let failed: Bool
  let scanned: (PairingLink.Destination) -> Void
  @State private var rejected = false
  @State private var scanning = false
  @State private var destination: PairingLink.Destination?
  let submit: (String) -> Void
  @Binding var code: String
  @Environment(\.dismiss) private var dismiss
  private var valid: Bool { PairingLink.normalize(code) != nil }

  var body: some View {
    VStack(spacing: 18) {
      HStack {
        Button { dismiss() } label: { RoundIcon(symbol: "xmark", solid: true, size: 15) }
          .accessibilityLabel("Close").accessibilityIdentifier("pair.close")
        Spacer()
        if DataScannerViewController.isSupported && !LaunchMode.current.isUITest {
          Button { rejected = false; scanning = true } label: {
            Label("Scan QR code", systemImage: "qrcode.viewfinder").font(.instrument(.label))
              .foregroundStyle(HexStyle.ink).frame(minHeight: 44)
          }.disabled(busy)
        }
        Spacer()
        Color.clear.frame(width: 44, height: 44)
      }
      TextField("ABCD-EFGH", text: $code)
        .font(.counter(.title)).multilineTextAlignment(.center)
        .textInputAutocapitalization(.characters).autocorrectionDisabled()
        .submitLabel(.go).onSubmit { if valid && !busy { submit(code) } }
        .frame(minHeight: 56).background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.small))
        .accessibilityLabel("Pairing code").accessibilityIdentifier("pair.code")
      Button { submit(code) } label: {
        Group {
          if busy { ProgressView().tint(HexStyle.bg) }
          else { Text(failed ? "Retry" : "Join") }
        }.font(.instrument(.label, strong: true)).foregroundStyle(HexStyle.bg)
          .frame(maxWidth: .infinity, minHeight: 56)
          .background(valid ? HexStyle.ink : HexStyle.mute, in: RoundedRectangle(cornerRadius: HexStyle.large))
      }.disabled(!valid || busy)
        .accessibilityLabel(failed ? "Retry" : "Join").accessibilityIdentifier("pair.join")
      Spacer(minLength: 0)
    }.padding(20)
      .background(HexStyle.bg.ignoresSafeArea())
      .foregroundStyle(HexStyle.ink).buttonStyle(.plain)
      .presentationDetents([.medium])
      .preferredColorScheme(.dark)
      .fullScreenCover(isPresented: $scanning, onDismiss: {
        if let destination {
          self.destination = nil
          scanned(destination)
        }
      }) {
        PairScanner(onScan: { destination = $0; scanning = false },
          rejected: { rejected = true }, unavailable: { scanning = false })
          .ignoresSafeArea()
          .overlay(alignment: .bottom) {
            if rejected {
              Text("Not a scan code").padding().background(HexStyle.bg.opacity(0.8), in: Capsule())
                .foregroundStyle(HexStyle.ink).padding()
            }
          }
          .overlay(alignment: .topTrailing) {
            Button { scanning = false } label: { RoundIcon(symbol: "xmark", solid: true, size: 15) }
              .accessibilityLabel("Cancel").padding()
          }
      }
  }
}
