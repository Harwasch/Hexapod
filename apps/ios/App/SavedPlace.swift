#if canImport(SwiftUI) && os(iOS)
  import Foundation
  import LiveLink
  import SwiftUI
  import Upload

  /// Keep the automatic build attached to the saved place until the owner
  /// returns to the camera, scans more, or opens the full place history.
  @MainActor struct SavedPlace: View {
    let capture: LocalCapture
    let siteName: String?
    let siteID: UUID?
    let covered: Bool
    let poster: ScanPoster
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
    @State private var improving = false
    @State private var details = false
    @State private var viewer = PlaceViewer()
    @State private var trace = LaunchMode.current.isUITest ? PreviewTrace() : nil

    private var configuration: ServiceConfiguration { ServiceConfiguration(defaults: .standard) }
    private var offline: Bool { LaunchMode.current.usesFixtureProviders ? false : queue.offline }
    private var networked: Bool { !capture.isSimulated && !LaunchMode.current.isUITest }
    private var transfer: UploadPresentation {
      queue.presentation(for: capture, backgrounded: scenePhase == .background)
    }
    private var preview: AfterStop {
      let started = queue.states[capture.id] != nil || capture.upload != nil
      return AfterStop(upload: transfer, started: started, offline: offline,
        issue: queue.issues[capture.id], server: server, submissionFailed: failed)
    }
    private var feed: PlaceFeed? {
      guard networked, !offline, let sceneID else { return nil }
      return PlaceFeed(place: .scene(sceneID), configuration: configuration)
    }
    private var title: String { placeName ?? row?.placeName ?? siteName ?? "New place" }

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
      ZStack {
        HexStyle.bg.ignoresSafeArea()
        AfterStopPreview(capture: capture, state: preview, viewer: viewer,
          covered: covered || details, feed: feed, poster: poster, trace: trace).ignoresSafeArea()
        VStack(spacing: 8) {
          HStack(spacing: 10) {
            Button(action: close) { RoundIcon(symbol: "arrow.left") }
              .accessibilityLabel("Done").accessibilityIdentifier("build.close")
            Button(action: open) { Text(title).placeTitle().frame(minHeight: 44) }
              .accessibilityIdentifier("build.place")
            Spacer(minLength: 0)
            if row?.manifest?.simulated == true || capture.isSimulated { SimulatedTag() }
            Button { details = true } label: { RoundIcon(symbol: "ellipsis") }
              .accessibilityLabel("More").accessibilityIdentifier("build.more")
              .accessibilityValue(trace?.text ?? "")
          }.padding(.horizontal, 16)
          Spacer()
          if viewer.moved {
            Button { viewer.centre() } label: { RoundIcon(symbol: "scope") }
              .accessibilityLabel("Recenter").accessibilityIdentifier("build.center")
              .frame(maxWidth: .infinity, alignment: .trailing).padding(.horizontal, 16)
          }
          retryActions
          progress
        }
      }.preferredColorScheme(.dark).buttonStyle(.plain)
        .task {
          let local = capture
          row = await Task.detached(priority: .utility) { CaptureRow(local) }.value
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
        .sheet(isPresented: $details) {
          NavigationStack {
            ScrollView {
              VStack(alignment: .leading, spacing: 14) {
                HStack {
                  Text(title).placeTitle()
                  Spacer()
                  Button { details = false } label: { RoundIcon(symbol: "xmark") }
                    .accessibilityLabel("Close").accessibilityIdentifier("build.hide")
                }
                if let duration = row?.details?.duration {
                  Text(CapturePhase.time(duration)).font(.counter(.body))
                }
                Text(preview.status.label).font(.instrument(.label)).accessibilityIdentifier("build.detail")
                if ScanReadout.canImprove(scene: sceneID, networked: feed != nil,
                  ready: server?.step == "ready", failed: failed), focus != nil {
                  Button { improving = true } label: { Text("Improve an area").panelAction() }
                    .accessibilityIdentifier("build.improve")
                }
              }.padding(16)
            }
            .navigationDestination(isPresented: $improving) {
              if let sceneID {
                ImproveSheet(scanID: capture.id, sceneID: sceneID, focus: focus)
              }
            }
          }.presentationDetents([.medium, .large]).presentationBackground(HexStyle.up)
            .foregroundStyle(HexStyle.ink).buttonStyle(.plain)
        }
    }

    @ViewBuilder private var retryActions: some View {
      if let action = preview.action, let issue = queue.issues[capture.id] {
        Button {
          if action == .signIn { onSettings?() }
          else if action == .pickPlace { onSite() }
          else { Task { await upload(manual: true) } }
        } label: {
          TextPill(title: action == .signIn ? "Sign in" : action == .pickPlace ? "Pick place" : "Retry")
        }.accessibilityLabel(issue)
      }
      if failed {
        Button {
          failed = false
          retry += 1
        } label: { TextPill(title: "Retry") }.accessibilityIdentifier("build.retry")
      }
    }

    private var progress: some View {
      HStack(spacing: 18) {
        #if DEBUG
          if LaunchMode.current.showBuild {
            ProgressLine(status: preview.status).contentShape(Rectangle())
              .onTapGesture { server = StopBoard.next(server) }
          } else {
            ProgressLine(status: preview.status)
          }
        #else
          ProgressLine(status: preview.status)
        #endif
        Button { resume(sceneID ?? row?.visit?.sceneID) } label: {
          Label("Scan more", systemImage: "viewfinder")
            .font(.instrument(.body, strong: true)).padding(.horizontal, 16)
            .frame(minHeight: 44).foregroundStyle(HexStyle.bg).background(HexStyle.ink, in: Capsule())
        }.accessibilityLabel("Scan more").accessibilityIdentifier("build.resume")
      }.padding(.leading, 20).padding(.trailing, 14).padding(.vertical, 14)
        .background(HexStyle.up, in: RoundedRectangle(cornerRadius: HexStyle.large))
        .overlay { RoundedRectangle(cornerRadius: HexStyle.large).strokeBorder(HexStyle.line) }
        .padding(.horizontal, 12).padding(.bottom, 12)
    }
  }

  struct ProgressLine: View {
    let status: BuildStatus

    var body: some View {
      let line = status.line
      VStack(alignment: .leading, spacing: 8) {
        Text(line.word).font(.instrument(.body))
        GeometryReader { geometry in
          Capsule().fill(HexStyle.mute.opacity(0.3))
            .overlay(alignment: .leading) {
              if let fraction = line.fraction {
                Capsule().fill(HexStyle.ink).frame(width: geometry.size.width * CGFloat(fraction))
              }
            }
        }.frame(height: 3)
      }.frame(minHeight: 44).accessibilityElement(children: .ignore)
        .accessibilityLabel(status.label)
        .accessibilityValue(status.label)
        .accessibilityIdentifier("build.step")
    }
  }

  /// Make it better: the server's options with their price range and minutes.
  @MainActor struct ImproveSheet: View {
    let scanID: String
    let sceneID: UUID
    let focus: [Double]?
    var preset: [ImproveOption]? = nil
    var submitted: (() -> Void)? = nil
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
                Text(option.needsFocus == true ? "Improve an area" : option.label).font(.instrument(.label, strong: true))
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
                  .accessibilityLabel("Area").accessibilityIdentifier("improve.radius")
                Text(String(format: "%.1f m", radius)).font(.counter(.caption)).frame(width: 54)
              }
            }
          }
        }
      }.padding(20).presentationDetents([.medium]).preferredColorScheme(.dark).buttonStyle(.plain)
        .task(id: retry) {
          loading = true
          failed = false
          defer { loading = false }
          if let preset {
            options = preset
            return
          }
          do {
            options = try await SceneHTTP.improveOptions(scanID: scanID, sceneID: sceneID,
              configuration: configuration)
          } catch { failed = true }
        }
    }

    private func send(_ option: ImproveOption) async {
      guard sending == nil else { return }
      if LaunchMode.current.isUITest { submitted?(); return }
      sending = option.id
      defer { sending = nil }
      let area = option.needsFocus == true ? focus.map { ImproveFocus(center: $0, radiusM: radius) } : nil
      do {
        try await SceneHTTP.improve(option.id, focus: area, scanID: scanID, sceneID: sceneID,
          configuration: configuration)
        if let submitted { submitted() } else { dismiss() }
      } catch { failed = true }
    }
  }
#endif
