#if canImport(SwiftUI) && os(iOS)
  import Foundation
  import LiveLink
  import SwiftUI
  import Upload

  /// After Stop: no quality choice. The upload is already running; the automatic build is
  /// submitted once the place is known, and one step bar says what is happening.
  @MainActor struct ScanBuildSheet: View {
    let capture: LocalCapture
    let siteName: String?
    let siteID: UUID?
    /// Where the camera looked at Stop, in the scan's ARKit frame, for Focus area.
    let focus: [Double]?
    let onSettings: (() -> Void)?
    let onSite: () -> Void
    let resume: (UUID?) -> Void
    let close: () -> Void
    let open: () -> Void
    @State private var queue = CaptureUploadQueue.shared
    @Environment(\.scenePhase) private var scenePhase
    @State private var placeName: String?
    @State private var row: CaptureRow?
    @State private var sceneID: UUID?
    @State private var failed = false
    @State private var retry = 0
    @State private var server: ScanProgress?
    @State private var poster: UIImage?
    @State private var improving = false

    private var configuration: ServiceConfiguration { ServiceConfiguration(defaults: .standard) }
    private var offline: Bool { LaunchMode.current.usesFixtureProviders ? false : queue.offline }
    private var networked: Bool { !capture.isSimulated && !LaunchMode.current.isUITest }
    private var transfer: UploadPresentation {
      queue.presentation(for: capture, backgrounded: scenePhase == .background)
    }
    private var status: BuildStatus {
      let started = queue.states[capture.id] != nil || capture.upload != nil
      return BuildStatus.of(upload: transfer, started: started, offline: offline, server: server)
    }
    private var title: String { placeName ?? row?.placeName ?? siteName ?? "Places" }

    /// Stop the server-side scan and submit the automatic build. Detached: closing this
    /// screen never loses the build. Retry shows only when that pass did not get a build in.
    private func submit() async {
      guard networked else { return }
      let directory = capture.directory, configuration = self.configuration
      // Admission usually named the place already: show its steps while Stop runs.
      if sceneID == nil { sceneID = ScanVisit.read(directory)?.sceneID }
      let built = await Task.detached(priority: .utility) {
        await RecoveredBuild.shared.submit(directory, configuration: configuration)
      }.value
      guard !Task.isCancelled else { return }
      failed = !built
      if let visit = ScanVisit.read(directory) {
        sceneID = visit.sceneID ?? sceneID
        if let name = visit.name, !name.isEmpty, name != "iPhone scan" { placeName = name }
      }
      if let sceneID, let name = placeName ?? siteName {
        UserDefaults.standard.set(name, forKey: "hex.place." + sceneID.uuidString)
      }
    }

    private func upload(manual: Bool = false) async {
      await queue.enqueue(capture, siteName: siteName, siteID: siteID, manual: manual)
    }

    var body: some View {
      GeometryReader { geometry in
        ZStack(alignment: .bottom) {
          HexStyle.bg
          if let poster {
            Image(uiImage: poster).resizable().scaledToFill()
              .frame(width: geometry.size.width, height: geometry.size.height).clipped()
          }
          HexStyle.bg.opacity(0.55)
          VStack {
            HStack {
              Button(action: close) { TextPill(title: "Done", solid: false) }
                .accessibilityIdentifier("build.close")
              Spacer()
              if row?.manifest?.simulated == true || capture.isSimulated { SimulatedTag() }
            }.padding(.top, 58).padding(.horizontal, 20)
            Spacer()
            sheet
          }
        }
      }.ignoresSafeArea().preferredColorScheme(.dark).buttonStyle(.plain)
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
        .task {
          let local = capture
          row = await Task.detached(priority: .utility) { CaptureRow(local) }.value
          poster = await CapturePreview.image(directory: capture.directory)
        }
        .task(id: retry) { await submit() }
        .task(id: sceneID) {
          // Server steps once the place is known; a missing route just leaves the upload view.
          guard networked, let sceneID else { return }
          while !Task.isCancelled {
            if let next = try? await SceneHTTP.progress(scanID: capture.id, sceneID: sceneID,
              configuration: configuration) { server = next }
            if server?.step == "ready" || server?.step == "failed" { return }
            do { try await Task.sleep(for: .seconds(3)) } catch { return }
          }
        }
        .task {
          guard !LaunchMode.current.isUITest else { return }
          while !Task.isCancelled && queue.states[capture.id]?.uploadComplete != true {
            do { try await Task.sleep(for: .seconds(1)) } catch { return }
            await queue.refresh(capture, reconcile: true)
          }
        }
        .onChange(of: queue.offline) { _, offline in
          // Back online after a failed pass: try once more (Stop first, so never twice).
          if !offline && failed {
            failed = false
            retry += 1
          }
        }
        .onChange(of: siteID) { _, _ in Task { await upload() } }
        .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await upload() } } }
        .sheet(isPresented: $improving) {
          if let sceneID {
            ImproveSheet(scanID: capture.id, sceneID: sceneID, focus: focus)
          }
        }
    }

    private var sheet: some View {
      VStack(spacing: 16) {
        HStack(spacing: 12) {
          Button(action: open) {
            HStack(spacing: 12) {
              CaptureThumbnail(video: capture.directory.appendingPathComponent("rgb.mov"))
                .frame(width: 52, height: 52).clipShape(RoundedRectangle(cornerRadius: HexStyle.small))
              VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                  Text(title).placeTitle(.label)
                  Image(systemName: "chevron.right").font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(HexStyle.mute)
                }
                Text(CapturePhase.time(row?.details?.duration ?? 0))
                  .font(.counter(.caption)).foregroundStyle(HexStyle.mute)
              }
            }
          }.accessibilityIdentifier("build.place")
          Spacer(minLength: 0)
          if transfer.canRetry, let issue = queue.issues[capture.id] {
            Button {
              if issue == "Sign in" { onSettings?() }
              else if issue == "Location needed" { onSite() }
              else { Task { await upload(manual: true) } }
            } label: {
              TextPill(title: issue == "Sign in" ? "Sign in" : issue == "Location needed" ? "Pick place" : "Retry")
            }.accessibilityLabel(issue)
          }
        }
        StepBar(status: status)
        HStack(spacing: 10) {
          Button { resume(sceneID ?? row?.visit?.sceneID) } label: {
            Text("Keep scanning").panelAction()
          }.accessibilityIdentifier("build.resume")
          if failed {
            Button {
              failed = false
              retry += 1
            } label: {
              Label("Retry", systemImage: "arrow.clockwise").panelAction()
            }.accessibilityIdentifier("build.retry")
          } else {
            Button { improving = true } label: {
              Text("Improve").font(.instrument(.label, strong: true)).lineLimit(1).minimumScaleFactor(0.75)
                .frame(maxWidth: .infinity, minHeight: 56)
                .foregroundStyle(HexStyle.bg)
                .background(HexStyle.ink, in: RoundedRectangle(cornerRadius: HexStyle.large))
            }.disabled(sceneID == nil || !networked).accessibilityIdentifier("build.improve")
          }
        }
      }.scanSheet(0.96)
    }
  }

  /// Upload → Align → First model → Final model, then Ready. One label under it, in words.
  @MainActor struct StepBar: View {
    let status: BuildStatus

    var body: some View {
      VStack(alignment: .leading, spacing: 10) {
        HStack(spacing: 6) {
          ForEach(status.steps, id: \.rawValue) { step in
            VStack(alignment: .leading, spacing: 6) {
              GeometryReader { geometry in
                ZStack(alignment: .leading) {
                  Capsule().fill(HexStyle.ink.opacity(0.14))
                  Capsule().fill(color(step)).frame(width: geometry.size.width * fill(step))
                }
              }.frame(height: 6)
              Text(Self.name(step)).font(.instrument(.caption, strong: true)).lineLimit(1).minimumScaleFactor(0.8)
                .foregroundStyle(step == status.stage ? HexStyle.ink : HexStyle.mute)
            }
          }
        }
        Text(status.label).font(.instrument(.label, strong: true))
          .foregroundStyle(HexStyle.ink)
      }.accessibilityElement(children: .ignore)
        .accessibilityLabel(status.label)
        .accessibilityValue(status.label)
        .accessibilityIdentifier("build.step")
    }

    /// Upload the scan, line up its photos, show a first model, then the full one.
    static func name(_ step: BuildStatus.Stage) -> String {
      switch step {
      case .upload: "Upload"
      case .align: "Align"
      case .first: "First model"
      case .final: "Final model"
      case .ready: "Ready"
      }
    }

    private func fill(_ step: BuildStatus.Stage) -> CGFloat {
      if status.stage == .ready || step.rawValue < status.stage.rawValue { return 1 }
      guard step == status.stage else { return 0 }
      if status.failed { return 1 }
      return CGFloat(min(1, max(0.04, status.fraction ?? 0.04)))
    }

    private func color(_ step: BuildStatus.Stage) -> Color {
      guard step == status.stage else { return HexStyle.ink }
      return status.held ? HexStyle.mute : HexStyle.ink
    }
  }

  /// Make it better: the server's options with their price range and minutes.
  @MainActor struct ImproveSheet: View {
    let scanID: String
    let sceneID: UUID
    let focus: [Double]?
    @Environment(\.dismiss) private var dismiss
    @State private var options: [ImproveOption] = []
    @State private var loading = true
    @State private var failed = false
    @State private var sending: String?
    @State private var radius = 1.5
    @State private var retry = 0

    private var configuration: ServiceConfiguration { ServiceConfiguration(defaults: .standard) }

    var body: some View {
      VStack(spacing: 12) {
        if loading { ProgressView().frame(height: 120) }
        if failed {
          Button { retry += 1 } label: { Label("Retry", systemImage: "arrow.clockwise").panelAction() }
            .accessibilityIdentifier("improve.retry")
        }
        ForEach(options) { option in
          VStack(spacing: 8) {
            Button { Task { await send(option) } } label: {
              HStack {
                Text(option.label).font(.instrument(.label, strong: true))
                Spacer()
                Text("\(option.minutes) min").font(.counter(.caption)).foregroundStyle(HexStyle.mute)
                Text(option.price).font(.counter(.body)).foregroundStyle(HexStyle.ink)
                if sending == option.id { ProgressView() }
              }.padding(.horizontal, 16).frame(maxWidth: .infinity, minHeight: 56)
                .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large))
            }.disabled(sending != nil || (option.needsFocus == true && focus == nil))
              .accessibilityIdentifier("improve.\(option.id)")
            if option.needsFocus == true, focus != nil {
              HStack {
                Text("Area").font(.instrument(.body, strong: true)).foregroundStyle(HexStyle.mute)
                Slider(value: $radius, in: 0.5...5, step: 0.5).tint(HexStyle.ink)
                Text(String(format: "%.1f m", radius)).font(.counter(.caption)).frame(width: 54)
              }.accessibilityIdentifier("improve.radius")
            }
          }
        }
      }.padding(20).presentationDetents([.medium]).preferredColorScheme(.dark).buttonStyle(.plain)
        .task(id: retry) {
          loading = true
          failed = false
          defer { loading = false }
          do {
            options = try await SceneHTTP.improveOptions(scanID: scanID, sceneID: sceneID,
              configuration: configuration)
          } catch { failed = true }
        }
    }

    private func send(_ option: ImproveOption) async {
      guard sending == nil else { return }
      sending = option.id
      defer { sending = nil }
      let area = option.needsFocus == true ? focus.map { ImproveFocus(center: $0, radiusM: radius) } : nil
      do {
        try await SceneHTTP.improve(option.id, focus: area, scanID: scanID, sceneID: sceneID,
          configuration: configuration)
        dismiss()
      } catch { failed = true }
    }
  }
#endif
