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
    let complete: (ScanBuild) -> Void
    @State private var queue = CaptureUploadQueue.shared
    @Environment(\.scenePhase) private var scenePhase
    private var transfer: UploadPresentation {
      queue.presentation(for: capture, backgrounded: scenePhase == .background)
    }
    @State private var flow = ScanFlow()
    @State private var choice = ScanBuild()
    @State private var sceneID: UUID?
    @State private var failed = false

    private struct Decision: Decodable {
      let id: UUID
      let quality: ScanQuality?
      let keepImproving: Bool
    }

    private func post(_ path: String, build: ScanBuild? = nil) async throws -> Decision {
      let config = ServiceConfiguration(defaults: .standard)
      guard let root = config.apiRoot,
        root.scheme == "https"
          || (root.scheme == "http" && ["localhost", "127.0.0.1"].contains(root.host ?? ""))
      else { throw URLError(.badURL) }
      var request = URLRequest(url: root.appendingPathComponent("scenes/" + path))
      request.httpMethod = "POST"
      request.timeoutInterval = 8
      if !config.writeToken.isEmpty {
        request.setValue("Bearer " + config.writeToken, forHTTPHeaderField: "Authorization")
      }
      if let build {
        request.httpBody = try JSONEncoder().encode(build)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      }
      let (data, response) = try await URLSession.shared.data(for: request)
      guard (response as? HTTPURLResponse)?.statusCode == 200 else {
        throw URLError(.badServerResponse)
      }
      return try JSONDecoder().decode(Decision.self, from: data)
    }

    private func receive(_ decision: Decision) {
      sceneID = decision.id
      if let quality = decision.quality {
        let build = ScanBuild(quality: quality, keepImproving: decision.keepImproving)
        if flow.accept(build) { complete(build) }
      }
    }

    private func submit() async {
      let build = choice
      guard flow.submit(build) else { return }
      failed = false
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
          if flow.accept(build) { complete(build) }
        } else {
          flow.retry()
          failed = true
        }
      }
    }

    private func upload() async {
      await queue.enqueue(capture, siteName: siteName, siteID: siteID)
    }

    var body: some View {
      VStack {
        Spacer()
        VStack(spacing: 16) {
          HStack {
            Text("Quality").font(.title2.bold())
            Spacer()
            if capture.isSimulated { Text("Simulated").font(.caption.bold()) }
            if transfer.canRetry, let issue = queue.issues[capture.id] {
              Button {
                if issue == "Sign in" {
                  onSettings?()
                } else if issue == "Location needed" {
                  onSite()
                } else {
                  Task { await upload() }
                }
              } label: {
                Image(systemName: "arrow.clockwise.icloud").frame(width: 44, height: 44)
              }.accessibilityLabel(issue)
            } else {
              UploadIndicator(upload: transfer)
                .accessibilityIdentifier(
                  transfer.phase == .stored ? "upload.complete" : "upload.progress")
            }
          }
          VStack(spacing: 0) {
            ForEach(ScanQuality.allCases, id: \.self) { quality in
              Button {
                choice.quality = quality
              } label: {
                HStack(spacing: 12) {
                  Image(systemName: choice.quality == quality ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(choice.quality == quality ? Color.blue : Color.secondary)
                  Text(quality.rawValue.capitalized).fontWeight(.semibold)
                  Image(systemName: quality == .fast ? "iphone" : "cloud")
                    .font(.caption).foregroundStyle(.secondary)
                  Spacer()
                  Text(quality.price).monospacedDigit().foregroundStyle(.secondary)
                }.padding(.horizontal, 14).frame(minHeight: 50).contentShape(Rectangle())
              }.accessibilityAddTraits(choice.quality == quality ? .isSelected : [])
              if quality != .max { Divider().padding(.leading, 46) }
            }
          }.background(.white.opacity(0.065), in: RoundedRectangle(cornerRadius: 16))
          Toggle("Keep improving", isOn: $choice.keepImproving).tint(.blue)
          Button {
            Task { await submit() }
          } label: {
            HStack {
              if failed { Image(systemName: "arrow.clockwise") }
              Text("Build").bold()
            }.frame(maxWidth: .infinity, minHeight: 50)
              .background(HexStyle.red, in: Capsule())
          }.accessibilityIdentifier("quality.build")
        }
        .disabled(flow.phase != .choosing)
        .padding(22).background(.ultraThickMaterial, in: RoundedRectangle(cornerRadius: 28))
        .frame(maxWidth: 440).padding(14)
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
            receive(decision)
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
