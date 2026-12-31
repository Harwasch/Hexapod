import ARAnswer
import Foundation
import Globe
import Perception
import Router
import SwiftUI
import UniformTypeIdentifiers
import Voice

@MainActor struct CameraHost: View {
  let registry: PieceRegistry
  @Environment(\.scenePhase) private var phase
  @State private var links = PairingLink.Inbox()
  @State private var appeared = false
  @State private var model: CameraModel?
  @AppStorage("hex.camera.revision") private var providers = ""
  @State private var revision = UUID()
  @State private var showSettings = false
  /// Places is home. The camera opens from New place, a Place's Scan or a pairing code.
  @State private var camera = false
  private struct BrowserRequest: Identifiable { let id: String }
  @State private var browser: BrowserRequest?
  @State private var pendingBrowser: BrowserRequest?
  @State private var showPair = false
  @State private var pairCode = ""
  @State private var pairing: Task<Void, Never>?
  @State private var pairFailed = false
  @AppStorage("hex.testflight.debugEnabled") private var testFlightDebug = false
  private var menuEnabled: Bool {
    #if DEBUG
      let debug = true
    #else
      let debug = false
    #endif
    return PieceRegistry.menuAvailable(
      debug: debug, receipt: Bundle.main.appStoreReceiptURL?.lastPathComponent,
      enabled: testFlightDebug)
  }
  private var content: some View {
    Group {
      if !camera {
        CapturesScreen(registry: registry, initialScan: model?.requestedPlace,
          scan: { row in open(row, start: row != nil) }, home: true,
          settings: { showSettings = true })
      } else if let model {
        CameraScreen(model: model, registry: registry, onCaptures: { camera = false },
          onSettings: { showSettings = true }, covered: showSettings || showPair || browser != nil,
          makeDroneConsole: DroneHost.maker(model)).id(revision)
      } else {
        ZStack(alignment: .bottom) {
          HexStyle.bg.ignoresSafeArea()
          HStack {
            Button("Captures", systemImage: "square.grid.2x2") { camera = false }
              .instrument().accessibilityIdentifier("home.captures")
            Button("Retry", systemImage: "camera") { apply() }.instrument().foregroundStyle(HexStyle.ink)
            Button("Settings", systemImage: "gearshape") { showSettings = true }
              .instrument().accessibilityIdentifier("home.settings")
          }.labelStyle(.iconOnly).padding(16).background(.regularMaterial, in: Capsule()).padding()
        }
      }
    }
    .navigationDestination(isPresented: $showSettings) {
      SettingsScreen(registry: registry, connect: { showPair = true }, scanFromStorage: model?.savedCapture == nil ? { row in
        showSettings = false
        open(row, start: true)
      } : nil)
    }
  }

  // Keep both handlers mounted when navigating away from Places or changing cameras.
  var body: some View {
    NavigationStack { content }
      .onAppear {
        if model == nil { apply() }
        appeared = true
        deliver()
      }
      .onChange(of: providers) { _, _ in apply() }
      .onChange(of: testFlightDebug) { _, _ in apply() }
      .onOpenURL { receive(.openURL($0)) }
      .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) {
        receive(.browsingWeb($0.webpageURL))
      }
      .onChange(of: phase == .active && readyForLink) { _, ready in
        if ready { deliver() }
      }
      .sheet(item: $browser) { request in
        BrowserApproval(code: request.id, configuration: registry.configuration)
      }
      .sheet(isPresented: $showPair, onDismiss: {
        cancelPairing()
        links.dismissed()
        pairCode = ""
        if let pendingBrowser {
          browser = pendingBrowser
          self.pendingBrowser = nil
        }
      }) {
        PairSheet(busy: pairing != nil, failed: pairFailed, scanned: handle, submit: pair, code: $pairCode)
      }
  }

  private var readyForLink: Bool { appeared && pairing == nil && browser == nil && pendingBrowser == nil }

  private func receive(_ delivery: PairingLink.Delivery) {
    links.receive(delivery)
    deliver()
  }

  private func deliver() {
    if let destination = links.take(active: phase == .active, ready: readyForLink) {
      handle(destination)
    }
  }

  private func handle(_ destination: PairingLink.Destination) {
    switch destination {
    case .pair(let code): pair(code)
    case .authorize(let code):
      let request = BrowserRequest(id: code)
      if showPair { pendingBrowser = request; showPair = false }
      else { browser = request }
    }
  }
  private func open(_ row: ScanTarget?, start: Bool) {
    cancelPairing()
    model?.requestScan(row, start: start)
    camera = true
  }
  private func cancelPairing() {
    pairing?.cancel()
    pairing = nil
    pairFailed = false
  }
  /// Spend a laptop code, then record straight into that place.
  private func pair(_ code: String) {
    guard pairing == nil else { return }
    if model == nil { apply() }
    pairCode = code
    showPair = true
    guard let model else { pairFailed = true; return }
    switch PairingLink.action(model.capturePhase, requested: model.scanRequested || model.findingPlace != nil,
      training: model.trainingBusy, saved: model.savedCapture != nil, hasWriter: RecordingDirectories.shared.hasActive) {
    case .failed: pairFailed = true; return
    case .dismissAndPair: model.dismissCapture()
    case .pair: break
    }
    pairFailed = false
    let configuration = registry.configuration
    pairing = Task {
      do {
        // Fixture launches stay offline, including the failed-pair Scan path.
        if LaunchMode.current.isUITest { throw PairingError.unavailable }
        let place = try await PairingHTTP.redeem(code, configuration: configuration)
        guard !Task.isCancelled, showPair else { return }
        links.redeemed(code)
        pairing = nil
        PairingHTTP.remember(place)
        showPair = false
        showSettings = false
        open(place.target, start: true)
      } catch {
        guard !Task.isCancelled, showPair else { return }
        pairing = nil
        pairFailed = true
      }
    }
  }
  private func apply() {
    let pendingCapture = model?.savedCapture
    let duration = model?.captureDuration ?? 0
    model?.suspend()
    model = nil
    do {
      let refreshed = PieceRegistry(defaults: registry.defaults, configuration: registry.configuration,
        liveSplatPreference: registry.liveSplatPreference)
      model = CameraModel(providers: try refreshed.makeCamera(useTestChoices: menuEnabled))
      if UIFixtureLaunch.active {
        // The recorded replay has no device GPS. An explicit fixture site supplies
        // placement without changing the user's saved current-site preferences.
        model?.siteID = FakeGlobeDataSource.siteID
        model?.siteName = "Living room"
      }
      model?.savedCapture = pendingCapture
      model?.captureDuration = duration
    } catch { model = nil }
    revision = UUID()
  }
}

/// The host gates access in DEBUG/TestFlight. Module screens require SwiftUI.
@MainActor struct PieceDebugMenu: View {
  let registry: PieceRegistry
  let apply: () -> Void
  @State private var choices: [String: String] = [:]
  @State private var result = ""
  @AppStorage("hex.testflight.debugEnabled") private var testingEnabled = false
  @AppStorage("globeImplementation") private var globeImplementation = GlobeImplementation.defaultValue.rawValue
  @AppStorage(CameraExtras.scanTools) private var scanTools = false
  @State private var importFixture = false
  var body: some View {
    NavigationStack {
      Form {
        Toggle("Enable testing", isOn: $testingEnabled).toggleStyle(HexToggleStyle())
        Toggle("Scan tools", isOn: $scanTools).toggleStyle(HexToggleStyle())
          .accessibilityIdentifier("testing.scanTools")
        Section("Providers") {
          ForEach(PieceRegistry.options, id: \.key) { option in
            Picker(
              option.title,
              selection: Binding(
                get: { choices[option.key] ?? registry.choice(option.key) },
                set: {
                  choices[option.key] = $0
                  registry.choose($0, for: option.key)
                }
              )
            ) { ForEach(option.choices, id: \.self) { Text($0).tag($0) } }
          }
          Button("Import selected fixture folder") { importFixture = true }
          Button("Apply camera providers", action: apply)
          Button("Use real providers") {
            for (key, value) in [
              "capture": "live", "voice": "real", "planner": "real", "perception": "real",
              "deep": registry.configuration.cloudConfigured ? "cloud" : "offline",
              "liveSplat": "real", "globe": "real", "overlay": "real",
            ] { registry.choose(value, for: key) }
            choices = [:]
            apply()
          }
        }
        Section("Globe renderer") {
          // Cesium (bundled web globe) is the default; Apple Maps 3D is the second
          // implementation behind the same Globe protocol. GlobeView reads this key.
          Picker("Renderer", selection: $globeImplementation) {
            ForEach(GlobeImplementation.allCases, id: \.rawValue) { Text($0.rawValue).tag($0.rawValue) }
          }
          NavigationLink("Cesium globe with fixture data") { GlobeDebugView() }
        }
        #if canImport(Msplat)
          if testingEnabled {
            Section {
              NavigationLink {
                TrainBenchmarkScreen()
              } label: {
                Label("Benchmark train", systemImage: "timer")
              }
            }
          }
        #endif
        Section("Run pieces alone") {
          NavigationLink("Voice") { VoiceDebugScreen() }
          NavigationLink("Router") { RouterDebugScreen() }
          NavigationLink("Perception") {
            PerceptionDebugScreen(directory: registry.fixtureDirectory)
          }
          NavigationLink("ARAnswer") { ARAnswerDebugScreen() }
          Button("Probe selected LiveSplat") {
            Task {
              do {
                result = try await registry.liveSplat.resolve(registry.choice("liveSplat")).run()
              } catch { result = String(describing: error) }
            }
          }
          Button("Probe selected Globe data") {
            Task {
              do { result = try await registry.globe.resolve(registry.choice("globe")).run() } catch
              { result = String(describing: error) }
            }
          }
          Text(result)
        }
      }
      // Standalone probes intentionally run real services; fixture automation uses the app seams.
      .disabled(LaunchMode.current.isUITest)
      .navigationTitle("Piece testing")
    }
    .fileImporter(isPresented: $importFixture, allowedContentTypes: [.folder]) { selection in
      do {
        let source = try selection.get()
        let access = source.startAccessingSecurityScopedResource()
        defer { if access { source.stopAccessingSecurityScopedResource() } }
        let name = registry.choice("capture")
        guard ["yard-small", "yard-limited"].contains(name) else {
          throw ProviderError.fixtureNotSelected
        }
        // Copy once; future launches do not rely on a transient security-scoped URL.
        let destination = LaunchMode.current.captureRoot.deletingLastPathComponent()
          .appendingPathComponent("DebugFixtures/\(UUID().uuidString)")
        try FileManager.default.createDirectory(
          at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        try FileManager.default.copyItem(at: source, to: destination)
        _ = try FixtureReplay(directory: destination)
        registry.defaults.set(destination.path, forKey: "hex.fixture.\(name)")
        result = "Imported Simulated \(name)"
      } catch { result = String(describing: error) }
    }
  }
}
