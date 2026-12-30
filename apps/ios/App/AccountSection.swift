import AuthenticationServices
import SwiftUI

/// Settings › Account: sign in with an emailed code, then sign out or delete the account.
@MainActor struct AccountSection: View {
  let account: PhoneAccount
  @State private var email = ""
  @State private var code = ""
  @State private var busy = false
  @State private var failure: String?
  @State private var deleting = false
  @FocusState private var editing: Bool
  @Environment(\.webAuthenticationSession) private var browser

  private var providers: [String] {
    PhoneAccount.providers(Bundle.main.object(forInfoDictionaryKey: "HEX_SIGN_IN_PROVIDERS") as? String)
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      switch account.step {
      case .signedOut: signIn
      case .lapsed(let last): signIn.onAppear { if email.isEmpty { email = last } }
      case .code(let sent): enter(sent)
      case .age(_, let minimum): age(minimum)
      case .signedIn(_, let founder): signedIn(founder)
      }
      if let failure {
        Text(failure).font(.instrument(.body, strong: true)).foregroundStyle(HexStyle.ink)
          .accessibilityIdentifier("account.error")
      }
    }
    .padding(.horizontal, 14).padding(.bottom, 8)
    .disabled(busy).opacity(busy ? 0.6 : 1)
    .confirmationDialog("Delete account and all your places?", isPresented: $deleting,
      titleVisibility: .visible) {
      Button("Delete account", role: .destructive) { run { try await account.deleteAccount() } }
    }
  }

  @ViewBuilder private var signIn: some View {
    TextField("Email", text: $email)
      .keyboardType(.emailAddress).textContentType(.emailAddress)
      .textInputAutocapitalization(.never).autocorrectionDisabled()
      .frame(minHeight: 44).focused($editing).submitLabel(.continue).onSubmit { send() }
      .accessibilityIdentifier("account.email")
    action("Email me a code", "account.send", enabled: email.contains("@")) { send() }
    ForEach(providers, id: \.self) { provider in
      action(provider == "apple" ? "Continue with Apple" : "Continue with Google",
        "account.\(provider)") { open(provider) }
    }
  }

  @ViewBuilder private func enter(_ sent: String) -> some View {
    Text(sent).font(.instrument(.body, strong: true)).foregroundStyle(HexStyle.mute)
    TextField("Code", text: $code)
      .keyboardType(.numberPad).textContentType(.oneTimeCode)
      .frame(minHeight: 44).focused($editing).accessibilityIdentifier("account.code")
      .onAppear { editing = true }
    action("Sign in", "account.verify", enabled: code.filter(\.isNumber).count >= 6) {
      run {
        try await account.verify(code)
        code = ""
        await CaptureUploadQueue.shared.resumeQueued(models: .shared)
      }
    }
    plain("Send again", "account.resend") { run { try await account.sendCode(sent) } }
    plain("Use another email", "account.restart") { run { await account.signOut() } }
  }

  @ViewBuilder private func age(_ minimum: Int) -> some View {
    Text("Are you \(minimum) or older?").font(.instrument(.label))
    action("Yes", "account.ageYes") { run { try await account.confirmAge() } }
    plain("No", "account.ageNo") { run { await account.signOut() } }
  }

  @ViewBuilder private func signedIn(_ founder: Bool) -> some View {
    plain("Sign out", "account.signOut") { run { await account.signOut() } }
    if !founder {
      Button("Delete account") { deleting = true }
        .foregroundStyle(HexStyle.ink).frame(minHeight: 44)
        .accessibilityIdentifier("account.delete")
    }
  }

  private func action(_ title: String, _ id: String, enabled: Bool = true,
    _ perform: @escaping @MainActor () -> Void) -> some View {
    Button(action: perform) {
      Text(title).font(.instrument(.label, strong: true)).frame(maxWidth: .infinity, minHeight: 48)
        .foregroundStyle(HexStyle.bg)
        .background(HexStyle.ink.opacity(enabled ? 1 : 0.4), in: RoundedRectangle(cornerRadius: HexStyle.small))
    }.disabled(!enabled).accessibilityIdentifier(id)
  }

  private func plain(_ title: String, _ id: String, _ perform: @escaping @MainActor () -> Void) -> some View {
    Button(title, action: perform).foregroundStyle(HexStyle.mute).frame(minHeight: 44)
      .accessibilityIdentifier(id)
  }

  private func send() {
    guard email.contains("@") else { return }
    editing = false
    run { try await account.sendCode(email) }
  }

  private func open(_ provider: String) {
    run {
      guard let auth = account.auth, let callback = account.callback else {
        throw AccountError.unavailable
      }
      let (page, cookies) = try await auth.begin(provider, callback: callback)
      let returned = try await browser.authenticate(using: page, callbackURLScheme: "hex")
      try await account.finish(returned, cookies: cookies)
    }
  }

  private func run(_ work: @escaping @MainActor () async throws -> Void) {
    guard !busy else { return }
    busy = true
    failure = nil
    Task {
      defer { busy = false }
      do { try await work() } catch AccountError.code {
        failure = "Wrong or expired code"
      } catch AccountError.tooMany {
        failure = "Too many tries. Wait a few minutes."
      } catch is ASWebAuthenticationSessionError {
        // They closed the page.
      } catch { failure = "Couldn't reach sign-in" }
    }
  }
}
