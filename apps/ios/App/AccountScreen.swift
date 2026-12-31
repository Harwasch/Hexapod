import SwiftUI

/// Account destinations share one presentation so the back path also drops form secrets.
@MainActor struct AccountScreen: View {
  enum Page: String {
    case account = "Account", security = "Security", team = "Team", privacy = "Privacy"
    case organization = "Organization", plan = "Plan", deletion = "Delete account"
    case terms = "New terms", cancel = "Deletion scheduled"
  }

  let account: PhoneAccount
  @Environment(\.dismiss) private var dismiss
  @Environment(\.openURL) private var openURL
  @State private var page = Page.account
  @State private var busy = false
  @State private var failure: String?
  @State private var fresh = false
  @State private var name = ""
  @State private var email = ""
  @State private var role = PhoneRole.viewer
  @State private var invited = false
  @State private var organizations = [PhoneOrganization]()
  @State private var members = [PhoneMember]()
  @State private var billing: PhoneBilling?
  @State private var security: NeonAuth.Security?
  @State private var password = ""
  @State private var next = ""
  @State private var teams = [ExitTeam]()
  @State private var choices = [UUID: ExitTeam.Choice]()
  @State private var confirming = false
  @State private var download: URL?

  private var destination: Page {
    if let pending = account.pending, pending.blocked { return pending.deletionAt == nil ? .terms : .cancel }
    return page
  }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 12) {
        if account.pending?.blocked != true {
          Button {
            if page == .account { dismiss() }
            else { page = page == .deletion ? .privacy : .account }
          } label: {
            Image(systemName: page == .account ? "xmark" : "chevron.left").frame(width: 44, height: 44)
          }
          .accessibilityLabel(page == .account ? "Close" : "Back").accessibilityIdentifier("account.back").disabled(busy)
        }
        Text(destination.rawValue).font(.instrument(.title, strong: true))
          .accessibilityAddTraits(.isHeader).accessibilityIdentifier("account.title." + destination.rawValue)
        if busy { ProgressView().accessibilityLabel("Loading") }
        if account.signOutFailed { Text("Couldn’t sign out") }
        if let failure {
          Text(failure).accessibilityIdentifier("account.error")
          if fresh { row("Sign in again") { run { await account.signOut() } } }
          else { row("Retry") { run { try await load() } } }
        }
        if !busy { content }
      }
      .frame(maxWidth: .infinity, alignment: .leading).padding(22)
    }
    .background(HexStyle.bg.ignoresSafeArea()).foregroundStyle(HexStyle.ink)
    .preferredColorScheme(.dark).tint(HexStyle.ink).font(.instrument(.body))
    .buttonStyle(.plain)
    .task(id: destination) {
      password = ""
      next = ""
      email = ""
      invited = false
      if destination != .deletion { teams = []; choices = [:] }
      run { try await load() }
    }
    .onDisappear { if let download { try? FileManager.default.removeItem(at: download) } }
    .confirmationDialog("Delete account?", isPresented: $confirming, titleVisibility: .visible) {
      Button("Delete account", role: .destructive) {
        run {
          let decisions = try ExitTeam.decisions(teams, choices)
          teams = try await account.remove(decisions)
          choices = [:]
        }
      }
    }
  }

  @ViewBuilder private var content: some View {
    switch destination {
    case .terms, .cancel: pending
    case .account: profile
    case .team: teamPage
    case .security: securityPage
    case .privacy: privacyPage
    case .deletion: deletion
    case .organization:
      if organizations.isEmpty { Text("No organizations") }
      ForEach(organizations) { team in
        Button {
          run {
            try await account.reload(selecting: team.id)
            dismiss()
          }
        } label: {
          HStack {
            Text(team.name)
            Spacer()
            if team.id == account.profile?.organization.id { Image(systemName: "checkmark") }
          }.frame(minHeight: 48).contentShape(Rectangle())
        }.accessibilityValue(team.id == account.profile?.organization.id ? "Selected" : team.role.rawValue.capitalized)
      }
    case .plan:
      if let billing, let team = account.profile?.organization, team.managesPeople {
        Text(team.plan).font(.instrument(.label, strong: true))
        Text(billing.status)
      }
    }
  }

  @ViewBuilder private var profile: some View {
    if let profile = account.profile {
      let team = profile.organization
      if case .signedIn(let address, _) = account.step { Text(address) }
      field("Name", $name, id: "account.name")
      if name != profile.name && !team.suspended {
        primary("Save", enabled: !name.trimmingCharacters(in: .whitespaces).isEmpty) {
          run { try await account.client().rename(name); try await account.reload() }
        }
      }
      if account.hasGuestRecordings {
        row("On this phone") { account.showGuestRecordings(automatic: false) }
          .accessibilityIdentifier("account.guestList")
      }
      link(.organization, value: team.name)
      if account.auth?.hosted == true { link(.security) }
      if team.managesPeople {
        link(.team)
        if billing != nil { link(.plan, value: team.plan) }
      }
      link(.privacy)
      row("Sign out") { run { await account.signOut() } }
    }
  }

  @ViewBuilder private var teamPage: some View {
    if let team = account.profile?.organization, team.managesPeople {
      if !team.suspended {
        field("Email", $email, id: "invite.email").keyboardType(.emailAddress).textContentType(.emailAddress)
          .onChange(of: email) { _, value in if !value.isEmpty { invited = false } }
        Picker("Role", selection: $role) {
          ForEach(PhoneRole.allCases.filter { team.canInvite($0) }, id: \.self) {
            Text($0.rawValue.capitalized).tag($0)
          }
        }.frame(minHeight: 44)
        primary(invited ? "Invited" : "Invite", enabled: email.contains("@") && team.canInvite(role)) {
          run {
            try await account.client().invite(email, role: role, team: team)
            email = ""
            invited = true
          }
        }
      }
      if members.isEmpty { Text("No members") }
      ForEach(members) { member in
        VStack(alignment: .leading) {
          Text(member.name.isEmpty ? member.email ?? "Member" : member.name)
          Text(member.role.rawValue.capitalized).foregroundStyle(HexStyle.mute)
        }.frame(minHeight: 44).accessibilityElement(children: .combine)
      }
    }
  }

  @ViewBuilder private var securityPage: some View {
    if let security {
      Text(security.twoStep ? "Two-step on" : "Two-step off")
      ForEach(security.sessions) { device in
        if device.current { Text(device.name).frame(minHeight: 44) }
        else {
          row("End " + device.name) { update(["type": "revokeSession", "id": device.id]) }
        }
      }
      field("New email", $email, id: "security.email").keyboardType(.emailAddress)
      if email.contains("@") { row("Change email") { update(["type": "email", "email": email]) } }
      SecureField("Current password", text: $password).textContentType(.password).frame(minHeight: 48)
      SecureField("New password", text: $next).textContentType(.newPassword).frame(minHeight: 48)
      if !password.isEmpty && !next.isEmpty {
        primary("Change password") { update(["type": "password", "password": password, "next": next]) }
      }
    }
  }

  private func update(_ change: [String: String]) {
    run {
      defer { password = ""; next = ""; email = "" }
      _ = try await account.security(change: change)
      try await load()
    }
  }

  @ViewBuilder private var privacyPage: some View {
    if let privacy = account.privacy {
      ForEach(ConsentKind.allCases, id: \.self) { kind in
        if let choice = privacy.choice(kind), !choice.name.isEmpty {
          Toggle(choice.name, isOn: Binding(get: { choice.enabled }, set: { enabled in
            run { try await account.change(kind, enabled: enabled) }
          })).toggleStyle(HexToggleStyle()).frame(minHeight: 48).accessibilityIdentifier("choice." + kind.rawValue)
        }
      }
      if let job = privacy.export {
        Text(job.state)
        if job.state == "Ready" {
          ForEach(Array(job.parts.enumerated()), id: \.offset) { index, part in
            row("Download part " + String(index + 1)) {
              run {
                if let download { try? FileManager.default.removeItem(at: download) }
                download = try await account.download(part)
              }
            }
          }
          if let download { ShareLink(item: download).frame(minHeight: 48) }
        } else if job.state == "Preparing" {
          row("Refresh") { run { try await load() } }
        }
      }
      if privacy.export?.state != "Preparing" {
        row("Export my data") { run { try await account.client().export(); try await load() } }
      }
    }
    if case .signedIn(_, false) = account.step { link(.deletion) }
  }

  @ViewBuilder private var deletion: some View {
    if let impact = account.privacy?.deletion {
      Text("Erase on " + date(impact.eraseAt))
      ForEach(impact.items, id: \.self) { Text($0) }
    } else { Text("Account and personal places in 7 days") }
    ForEach(teams) { team in
      Text(team.name).font(.instrument(.label, strong: true))
      Picker(team.name, selection: Binding<ExitTeam.Choice?>(
        get: { choices[team.id] }, set: { choices[team.id] = $0 })) {
          Text("Choose").tag(ExitTeam.Choice?.none)
          ForEach(team.members, id: \.personId) { member in
            Text("Transfer to " + (member.email ?? member.name)).tag(Optional(ExitTeam.Choice.transfer(member.personId)))
          }
          Text("Delete team").tag(Optional(ExitTeam.Choice.delete))
        }.frame(minHeight: 48)
    }
    primary("Delete account", enabled: choices.count == teams.count) { confirming = true }
      .accessibilityIdentifier("account.delete")
  }

  @ViewBuilder private var pending: some View {
    if let pending = account.pending {
      if let when = pending.deletionAt {
        Text(date(when))
        primary("Cancel deletion") { run { try await account.resolvePending() } }
          .accessibilityIdentifier("account.cancelDeletion")
      } else {
        ForEach(pending.terms, id: \.document) { item in
          if let url = item.url(account.web) {
            Link(item.document + " " + item.version, destination: url).frame(minHeight: 48)
          }
        }
        primary("Agree", enabled: pending.terms.allSatisfy { $0.url(account.web) != nil }) {
          run { try await account.resolvePending() }
        }.accessibilityIdentifier("account.agree")
      }
      row("Sign out") { run { await account.signOut() } }
    }
  }

  private func date(_ value: String) -> String {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return (formatter.date(from: value) ?? ISO8601DateFormatter().date(from: value))?
      .formatted(date: .long, time: .shortened) ?? String(value.prefix(10))
  }

  private func field(_ label: String, _ text: Binding<String>, id: String) -> some View {
    TextField(label, text: text).textInputAutocapitalization(.never).autocorrectionDisabled()
      .padding(.horizontal, 14).frame(minHeight: 48)
      .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.small))
      .accessibilityLabel(label).accessibilityIdentifier(id)
  }

  private func link(_ target: Page, value: String = "") -> some View {
    Button { page = target } label: {
      HStack {
        Text(target.rawValue)
        Spacer()
        if !value.isEmpty { Text(value).foregroundStyle(HexStyle.mute) }
        Image(systemName: "chevron.right").accessibilityHidden(true)
      }.frame(minHeight: 48).contentShape(Rectangle())
    }.accessibilityIdentifier("account." + target.rawValue)
  }

  private func row(_ label: String, action: @escaping () -> Void) -> some View {
    Button(action: action) {
      Text(label).frame(maxWidth: .infinity, minHeight: 48, alignment: .leading).contentShape(Rectangle())
    }
  }

  private func primary(_ title: String, enabled: Bool = true, action: @escaping () -> Void) -> some View {
    Button(action: action) {
      Text(title).font(.instrument(.label, strong: true)).frame(maxWidth: .infinity, minHeight: 48)
        .foregroundStyle(HexStyle.bg)
        .background(HexStyle.ink.opacity(enabled ? 1 : 0.4), in: RoundedRectangle(cornerRadius: HexStyle.small))
    }.disabled(!enabled)
  }

  private func load() async throws {
    switch destination {
    case .account:
      name = account.profile?.name ?? ""
      if account.profile?.organization.managesPeople == true { billing = try await account.client().billing() }
    case .team:
      if account.profile?.organization.managesPeople == true { members = try await account.client().members() }
    case .security: security = try await account.security()
    case .organization: organizations = try await account.client().organizations().filter { $0.purgeAfter == nil }
    case .privacy: try await account.reload()
    case .terms, .cancel, .deletion, .plan: break
    }
  }

  private func run(_ operation: @escaping @MainActor () async throws -> Void) {
    guard !busy else { return }
    busy = true
    failure = nil
    fresh = false
    Task {
      defer { busy = false }
      do { try await operation() }
      catch AccountError.web {
        if let url = account.webDeletion { openURL(url) } else { failure = "Unavailable" }
      } catch AccountError.fresh {
        fresh = true
        failure = "Sign-in required"
      } catch AccountError.refused(503) { failure = "Temporarily unavailable" }
      catch is URLError { failure = "Offline" }
      catch { failure = "Couldn’t finish" }
    }
  }
}

@MainActor struct RecordingDecision: View {
  let close: () -> Void
  @State private var busy = false
  @State private var failure: String?

  var body: some View {
    VStack(spacing: 18) {
      Text("Recording").font(.instrument(.title, strong: true))
      if let failure { Text(failure) }
      if busy { ProgressView().accessibilityLabel("Loading") }
      if PhoneAccount.shared.profile?.organization.canScan == true && PhoneAccount.shared.privacy != nil {
        Button {
          busy = true
          Task {
            defer { busy = false }
            do {
              try await PhoneAccount.shared.change(.recording, enabled: true)
              guard ScanConsent.accepted() else { throw AccountError.unavailable }
              close()
            } catch is URLError { failure = "Offline" }
            catch { failure = "Temporarily unavailable" }
          }
        } label: {
          Text("Agree and scan").font(.instrument(.label, strong: true))
            .frame(maxWidth: .infinity, minHeight: 48).foregroundStyle(HexStyle.bg)
            .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.small))
        }.disabled(busy).accessibilityIdentifier("consent.agree")
      } else { Text("Scanning unavailable") }
      Button("Cancel", action: close).frame(minHeight: 48).disabled(busy)
    }
    .padding(24).font(.instrument(.body)).foregroundStyle(HexStyle.ink)
    .presentationBackground(HexStyle.bg).interactiveDismissDisabled(busy)
  }
}

@MainActor struct GuestRecordings: View {
  let account: PhoneAccount
  @State private var busy = false
  @State private var failed = false

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 16) {
        Text("On this phone").font(.instrument(.title, strong: true)).accessibilityAddTraits(.isHeader)
        if let offer = account.guestOffer {
          ForEach(offer.recordings, id: \.directory) { recording in
            HStack {
              Text(CaptureRow(recording).name)
              if !offer.available.contains(recording.id) {
                Image(systemName: "iphone").accessibilityLabel("On this phone")
              }
            }.frame(minHeight: 44)
          }
        }
        if failed { Text("Couldn’t finish") }
        if busy { ProgressView().accessibilityLabel("Loading") }
        Button("Add to this account") { decide(true) }
          .buttonStyle(.borderedProminent).tint(HexStyle.ink).foregroundStyle(HexStyle.bg)
          .controlSize(.large).accessibilityIdentifier("guest.add")
          .disabled(account.guestOffer?.available.isEmpty != false)
        Button("Keep on this phone") { decide(false) }
          .frame(minHeight: 48).accessibilityIdentifier("guest.keep")
      }
      .disabled(busy).font(.instrument(.body)).frame(maxWidth: .infinity, alignment: .leading).padding(22)
    }
    .background(HexStyle.bg.ignoresSafeArea()).foregroundStyle(HexStyle.ink).tint(HexStyle.ink)
  }

  private func decide(_ add: Bool) {
    guard let offer = account.guestOffer else { return }
    busy = true
    failed = false
    Task {
      defer { busy = false }
      do { try await account.decideGuests(add: add, offer: offer) }
      catch { failed = true; account.showGuestRecordings(automatic: false) }
    }
  }
}
