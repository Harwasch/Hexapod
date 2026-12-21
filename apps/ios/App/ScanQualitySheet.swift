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

    private struct Decision: Decodable {
      let id: UUID
      let name: String?
      let quality: ScanQuality?
      let keepImproving: Bool
    }

    private func post(_ path: String, build: ScanBuild? = nil) async throws -> Decision {
      let config = ServiceConfiguration(defaults: .standard)
      guard let root = config.sceneRoot else { throw URLError(.badURL) }
      var request = URLRequest(url: root.appendingPathComponent(path))
      request.httpMethod = "POST"
      request.timeoutInterval = 8
      if !config.writeToken.isEmpty {
        request.setValue("Bearer " + config.writeToken, forHTTPHeaderField: "Authorization")
      }
      if let build {
        request.httpBody = try JSONSerialization.data(withJSONObject: [
          "scanId": capture.id, "quality": build.quality.rawValue, "keepImproving": build.keepImproving,
        ])
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      }
      let (data, response) = try await URLSession.shared.data(for: request)
      guard (response as? HTTPURLResponse)?.statusCode == 200 else {
        throw URLError(.badServerResponse)
      }
      return try JSONDecoder().decode(Decision.self, from: data)
    }

    private func receive(_ decision: Decision) {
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
      if LaunchMode.current.usesFixtureProviders {
        sceneID = ScanVisit.read(capture.directory)?.sceneID ?? UUID()
        accept(build)
        return
      }
      do {
        if sceneID == nil && !capture.isSimulated && !LaunchMode.current.isUITest {
          receive(try await post("phone/" + capture.id + "/stop"))
        }
        guard case .submitting = flow.phase else { return }
        guard let sceneID else {
          throw URLError(.notConnectedToInternet)
        }
        receive(try await post(sceneID.uuidString + "/build", build: build))
      } catch {
        if sceneID == nil && build.quality == .fast && !build.keepImproving {
          accept(build)
        } else {
          flow.retry()
          failed = true
        }
      }
    }

    private func upload() async {
      await queue.enqueue(capture, siteName: siteName, siteID: siteID)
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
            else { Task { await upload() } }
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
        HexStyle.shade.opacity(0.5)
        VStack(spacing: 14) {
          header
          HStack(spacing: 10) {
            ForEach(ScanQuality.allCases, id: \.self) { card($0) }
          }.sensoryFeedback(.selection, trigger: choice.quality)
          Toggle(isOn: $choice.keepImproving) {
            HStack(spacing: 10) {
              Image(systemName: "arrow.up.right").foregroundStyle(HexStyle.teal)
              Text("Keep improving").font(.inter(15, .medium))
            }
          }.tint(HexStyle.teal).padding(.horizontal, 14).frame(minHeight: 52)
            .background(HexStyle.panel, in: RoundedRectangle(cornerRadius: 16))
            .accessibilityLabel("Keep improving")
          actions
        }.disabled(flow.phase != .choosing).scanSheet(0.96)
          .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
      }.ignoresSafeArea()
      .overlay(alignment: .top) {
        if row?.manifest?.simulated == true { SimulatedTag().padding(.top, 58) }
      }
      .task {
        let local = capture
        row = await Task.detached(priority: .utility) { CaptureRow(local) }.value
      }
      .preferredColorScheme(.dark).buttonStyle(.plain)
      .onChange(of: siteID) { _, _ in Task { await upload() } }
      .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await upload() } } }
      .task {
        flow.stop()
        guard !capture.isSimulated && !LaunchMode.current.isUITest else { return }
        while !Task.isCancelled {
          if flow.phase == .choosing,
            let decision = try? await post("phone/" + capture.id + "/stop"),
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
  }
#endif
