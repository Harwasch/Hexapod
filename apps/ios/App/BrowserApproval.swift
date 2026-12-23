import SwiftUI

/// Authorizing a browser never redeems a place code or starts the camera.
@MainActor struct BrowserApproval: View {
  let code: String
  let configuration: ServiceConfiguration
  @Environment(\.dismiss) private var dismiss
  @State private var approving = false
  @State private var failed = false

  var body: some View {
    VStack(spacing: 20) {
      Image(systemName: "laptopcomputer").font(.largeTitle).foregroundStyle(HexStyle.teal)
      Text("\(code.prefix(4))-\(code.suffix(4))").font(.counter(26))
      Button(failed ? "Retry" : "Sign in") { approving = true }
        .buttonStyle(.borderedProminent).disabled(approving)
      Button("Cancel", role: .cancel) { dismiss() }
    }
    .presentationDetents([.medium])
    .task(id: approving) {
      guard approving else { return }
      do {
        if LaunchMode.current.isUITest { throw PairingError.unavailable }
        try await PairingHTTP.authorize(code, configuration: configuration)
        if !Task.isCancelled { dismiss() }
      } catch {
        failed = true
        approving = false
      }
    }
  }
}
