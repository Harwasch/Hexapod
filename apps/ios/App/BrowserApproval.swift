import SwiftUI

/// Authorizing a browser never redeems a place code or starts a recording.
@MainActor struct BrowserApproval: View {
  let code: String
  let configuration: ServiceConfiguration
  @Environment(\.dismiss) private var dismiss
  @State private var label: String?
  @State private var approving = false
  @State private var failed = false
  @State private var attempt = 0

  var body: some View {
    VStack(spacing: 20) {
      Label(label ?? "Browser", systemImage: "laptopcomputer").foregroundStyle(HexStyle.teal)
      Text("\(code.prefix(4))-\(code.suffix(4))").font(.counter(26))
      if failed {
        Button("Retry") { attempt += 1 }
      } else {
        Button("Approve") { approving = true }
          .buttonStyle(.borderedProminent).disabled(approving || label == nil)
      }
      Button("Cancel", role: .cancel) { dismiss() }.disabled(approving)
    }
    .presentationDetents([.medium])
    .interactiveDismissDisabled(approving)
    .task(id: attempt) {
      failed = false
      label = nil
      do {
        if LaunchMode.current.isUITest { throw PairingError.unavailable }
        label = try await PairingHTTP.browserLabel(code, configuration: configuration)
      } catch { if !Task.isCancelled { failed = true } }
    }
    .task(id: approving) {
      guard approving, label != nil else { return }
      do {
        try await PairingHTTP.authorize(code, configuration: configuration)
        if !Task.isCancelled { dismiss() }
      } catch {
        failed = true
        approving = false
      }
    }
  }
}
