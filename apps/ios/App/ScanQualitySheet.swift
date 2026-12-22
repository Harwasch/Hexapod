#if canImport(SwiftUI) && os(iOS)
  import Foundation
  import LiveLink
  import SwiftUI

  @MainActor struct ScanQualitySheet: View {
    let capture: LocalCapture
    let siteName: String?
    let siteID: UUID?
    let onSettings: (() -> Void)?
    let onSite: () -> Void
    let resume: (UUID?) -> Void
    /// Build with the remembered choice (the Place's chips) without showing the sheet.
    /// A failed cloud submission shows the sheet so the choice can be retried.
    var automatic = false
    let complete: (ScanBuild) -> Void
    @State private var queue = CaptureUploadQueue.shared
    @Environment(\.scenePhase) private var scenePhase
    private var transfer: UploadPresentation {
      queue.presentation(for: capture, backgrounded: scenePhase == .background)
    }
    @State private var flow = ScanFlow()
    @State private var choice = LaunchMode.current.showBuild
      ? ScanBuild(quality: .high, keepImproving: true) : ScanPreferences.build()
    @State private var placeName: String?
    @State private var row: CaptureRow?
    @State private var sceneID: UUID?
    @State private var failed = false

    private var configuration: ServiceConfiguration { ServiceConfiguration(defaults: .standard) }

    private func receive(_ decision: SceneDecision) {
      guard !Task.isCancelled else { return }
      let firstDecision = sceneID != decision.id
      sceneID = decision.id
      if let name = decision.name, !name.isEmpty && name != "iPhone scan" { placeName = name }
      if firstDecision {
        if let name = placeName ?? siteName {
          UserDefaults.standard.set(name, forKey: "hex.place." + decision.id.uuidString)
        }
        try? ScanVisit(sceneID: decision.id, name: placeName ?? siteName).save(capture.directory)
      }
      if let quality = decision.quality {
        let build = ScanBuild(quality: quality, keepImproving: decision.keepImproving)
        accept(build)
      }
    }

    private func accept(_ build: ScanBuild) {
      guard flow.accept(build) else { return }
      try? ScanVisit(sceneID: sceneID, name: placeName ?? siteName, quality: build.quality)
        .save(capture.directory)
      complete(build)
    }

    private func submit() async {
      let build = choice
      guard flow.submit(build) else { return }
      failed = false
      switch QualityRoute.of(build, fixture: LaunchMode.current.usesFixtureProviders,
        simulated: capture.isSimulated, uiTest: LaunchMode.current.isUITest) {
      case .fixture:
        sceneID = ScanVisit.read(capture.directory)?.sceneID ?? UUID()
        accept(build)
        return
      case .local(let reconcile):
        // Never hold Fast's UI on Stop or a grant.
        accept(build)
        guard reconcile else { return }
        Task.detached(priority: .utility) { [capture, configuration] in
          await SceneHTTP.finishRoom(capture.directory, configuration: configuration, fast: true)
        }
        return
      case .cloud: break
      }
      do {
        if sceneID == nil && !capture.isSimulated && !LaunchMode.current.isUITest {
          receive(try await SceneHTTP.stop(capture.id, configuration: configuration))
        }
        guard case .submitting = flow.phase else { return }
        guard let sceneID else {
          throw URLError(.notConnectedToInternet)
        }
        receive(try await SceneHTTP.build(build, scanID: capture.id, sceneID: sceneID, configuration: configuration))
      } catch {
        flow.retry()
        failed = true
      }
    }

    private func upload(manual: Bool = false) async {
      await queue.enqueue(capture, siteName: siteName, siteID: siteID, manual: manual)
    }

    private var title: String { placeName ?? siteName ?? row?.placeName ?? "Places" }

    private var header: some View {
      HStack(spacing: 12) {
        CaptureThumbnail(video: capture.directory.appendingPathComponent("rgb.mov"))
          .frame(width: 52, height: 52).clipShape(RoundedRectangle(cornerRadius: 14))
        VStack(alignment: .leading, spacing: 2) {
          Text(title).placeTitle(19)
          let time = CapturePhase.time(row?.details?.duration ?? 0)
          Text("\(time) · \(row?.manifest?.frameCount ?? 0)")
            .font(.counter(13)).foregroundStyle(HexStyle.muted)
        }
        Spacer(minLength: 0)
        if transfer.canRetry, let issue = queue.issues[capture.id] {
          Button {
            if issue == "Sign in" { onSettings?() }
            else if issue == "Location needed" { onSite() }
            else { Task { await upload(manual: true) } }
          } label: {
            Image(systemName: "arrow.clockwise.icloud").frame(width: 44, height: 44)
          }.accessibilityLabel(issue)
        }
      }.accessibilityElement(children: .contain)
        .accessibilityIdentifier(transfer.phase == .stored ? "upload.complete" : "upload.progress")
        .accessibilityValue(transfer.phase == .stored ? "Stored in cloud" : transfer.percent)
    }

    private func card(_ quality: ScanQuality) -> some View {
      let selected = quality == choice.quality
      let shape = RoundedRectangle(cornerRadius: 18)
      return Button { choice.quality = quality } label: {
        VStack(spacing: 6) {
          QualityGlyph(quality: quality).frame(width: 26, height: 26)
            .foregroundStyle(selected ? HexStyle.amber : HexStyle.muted)
          Text(quality.rawValue.capitalized).font(.inter(15))
          Text("\(quality.minutes) min").font(.counter(12))
            .foregroundStyle(selected ? Color(red: 1, green: 207 / 255, blue: 135 / 255) : HexStyle.muted)
          Text(quality.price).font(.counter(13))
        }.lineLimit(1).minimumScaleFactor(0.7)
          .padding(.vertical, 14).padding(.horizontal, 6)
          .frame(maxWidth: .infinity, minHeight: 125)
          .background(selected ? HexStyle.amber.opacity(0.1) : HexStyle.panel, in: shape)
          .overlay(shape.strokeBorder(selected ? HexStyle.amber : .white.opacity(0.08),
            lineWidth: selected ? 2 : 1.5))
      }
      .accessibilityAddTraits(selected ? .isSelected : [])
      .accessibilityIdentifier("quality.\(quality.rawValue)")
    }

    private var actions: some View {
      HStack(spacing: 10) {
        Button { resume(sceneID ?? row?.visit?.sceneID) } label: {
          Image(systemName: "arrow.counterclockwise").font(.system(size: 21))
            .frame(width: 56, height: 56)
            .background(HexStyle.panel, in: RoundedRectangle(cornerRadius: 18))
        }.accessibilityLabel("Resume scan").accessibilityIdentifier("quality.resume")
        Button { Task { await submit() } } label: {
          HStack(spacing: 8) {
            if failed { Image(systemName: "arrow.clockwise") }
            if case .submitting = flow.phase { ProgressView().tint(HexStyle.background) }
            Text("Build").font(.inter(17))
          }.frame(maxWidth: .infinity, minHeight: 56)
            .foregroundStyle(Color(red: 26 / 255, green: 18 / 255, blue: 5 / 255))
            .background(HexStyle.amber, in: RoundedRectangle(cornerRadius: 18))
        }.accessibilityIdentifier("quality.build")
      }
    }

    var body: some View {
      ZStack(alignment: .bottom) {
        if automatic && !failed { saving } else { sheet }
      }.ignoresSafeArea()
      .task {
        let local = capture
        row = await Task.detached(priority: .utility) { CaptureRow(local) }.value
      }
      .preferredColorScheme(.dark).buttonStyle(.plain)
      .onChange(of: siteID) { _, _ in Task { await upload() } }
      .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await upload() } } }
      .task {
        flow.stop()
        if automatic { await submit() }
        guard !capture.isSimulated && !LaunchMode.current.isUITest else { return }
        while !Task.isCancelled {
          if flow.phase == .choosing,
            let decision = try? await SceneHTTP.stop(capture.id, configuration: configuration),
            !Task.isCancelled
          {
            if flow.phase == .choosing { receive(decision) }
          }
          do { try await Task.sleep(for: .seconds(2)) } catch { return }
        }
      }
      .task {
        guard !LaunchMode.current.isUITest else { return }
        while !Task.isCancelled && queue.states[capture.id]?.uploadComplete != true {
          do { try await Task.sleep(for: .seconds(1)) } catch { return }
          await queue.refresh(capture, reconcile: true)
        }
      }
    }

    @ViewBuilder private var saving: some View {
      if LaunchMode.current.isUITest {
        Color.clear
      } else {
        HexStyle.shade.opacity(0.5).overlay { ProgressView().tint(HexStyle.teal) }
      }
    }

    private var sheet: some View {
      ZStack(alignment: .bottom) {
        HexStyle.shade.opacity(0.5)
        VStack(spacing: 14) {
          header
          HStack(spacing: 10) {
            ForEach(ScanQuality.allCases, id: \.self) { card($0) }
          }.sensoryFeedback(.selection, trigger: choice.quality)
          Toggle(isOn: $choice.keepImproving) {
            HStack(spacing: 10) {
              ScanSymbol.improving.icon(20).foregroundStyle(HexStyle.teal)
              Text("Keep improving").font(.inter(15, .medium))
            }
          }.tint(HexStyle.teal).padding(.horizontal, 14).frame(minHeight: 52)
            .background(HexStyle.panel, in: RoundedRectangle(cornerRadius: 16))
            .accessibilityLabel("Keep improving")
          actions
        }.disabled(flow.phase != .choosing).scanSheet(0.96)
          .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
      }
      .overlay(alignment: .top) {
        if row?.manifest?.simulated == true { SimulatedTag().padding(.top, 58) }
      }
    }
  }
#endif
