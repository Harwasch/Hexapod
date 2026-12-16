import ARAnswer
import AVFoundation
import AVKit
import Capture
import Globe
import LiveSplat
import SwiftUI
import Upload

private enum CameraStyle {
  static let background = Color(red: 13 / 255, green: 21 / 255, blue: 23 / 255)
  static let panel = Color(red: 20 / 255, green: 32 / 255, blue: 35 / 255)
  static let teal = Color(red: 63 / 255, green: 208 / 255, blue: 201 / 255)
  static let amber = Color(red: 1, green: 181 / 255, blue: 71 / 255)
  static let red = Color(red: 1, green: 77 / 255, blue: 77 / 255)
  static let text = Color(red: 228 / 255, green: 236 / 255, blue: 233 / 255)
  static let muted = Color(red: 138 / 255, green: 160 / 255, blue: 155 / 255)
}

/// Navigation belongs to HomeScreen; the camera remains the full-bleed home surface.
@MainActor struct CameraScreen: View {
  @Environment(\.scenePhase) private var scenePhase
  @State private var model: CameraModel
  @State private var flash = false
  @State private var isPressing = false
  @State private var showSites = false
  @State private var trainCapture: LocalCapture?
  private let registry: PieceRegistry?
  @State private var latestThumbnail: UIImage?
  @State private var fixtureBackground: UIImage?
  private let onCaptures: (() -> Void)?
  private let onSettings: (() -> Void)?
  private let onGlobe: (() -> Void)?

  init(
    model: CameraModel, registry: PieceRegistry? = nil, onCaptures: (() -> Void)? = nil,
    onSettings: (() -> Void)? = nil, onGlobe: (() -> Void)? = nil
  ) {
    _model = State(initialValue: model)
    self.registry = registry
    self.onCaptures = onCaptures
    self.onSettings = onSettings
    self.onGlobe = onGlobe
  }

  var body: some View {
    ZStack {
      CameraStyle.background.ignoresSafeArea()
      cameraSurface
      LinearGradient(
        colors: [.clear, .black.opacity(0.65)], startPoint: .center, endPoint: .bottom
      )
      .ignoresSafeArea().allowsHitTesting(false).opacity(trainCapture == nil ? 1 : 0)
      GeometryReader { _ in
        ForEach(model.screenPins) { pin in
          Button {
            model.openPin(pin.id)
          } label: {
            Text("\(pin.id + 1)").font(.system(size: 13, weight: .bold, design: .rounded))
              .foregroundStyle(.black).frame(width: 24, height: 24)
              .background(CameraStyle.teal, in: Circle())
              .overlay(Circle().stroke(.white.opacity(0.9), lineWidth: 1.5))
              .shadow(radius: 3)
              .frame(width: 44, height: 44).contentShape(Rectangle())
          }.accessibilityLabel("Subject \(pin.id + 1)")
            .accessibilityIdentifier("answer.pin.\(pin.id + 1)")
            .position(x: pin.x, y: pin.y)
        }
      }.ignoresSafeArea().opacity(trainCapture == nil ? 1 : 0).allowsHitTesting(trainCapture == nil)
      RoundedRectangle(cornerRadius: 44)
        .strokeBorder(.white, lineWidth: 5)
        .opacity(flash ? 0.9 : 0)
        .ignoresSafeArea().allowsHitTesting(false).accessibilityHidden(true)
        .onChange(of: model.stillCount) { old, count in
          guard model.recording, model.modelMode, count > old else { return }
          UIImpactFeedbackGenerator(style: .light).impactOccurred()
          flash = true
          Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(45))
            withAnimation(.easeOut(duration: 0.12)) { flash = false }
          }
        }
      CameraTimeline { date in
        GeometryReader { geometry in
          VStack {
            header(at: date)
            if model.recording, !model.modelMode, let tip = model.scanGuidance.tip {
              Image(systemName: tip.symbol).accessibilityLabel(tip.rawValue)
                .font(.system(size: 15, weight: .semibold))
                .padding(.horizontal, 15).padding(.vertical, 10)
                .background(.ultraThinMaterial, in: Capsule())
                .overlay(Capsule().stroke(.white.opacity(0.14), lineWidth: 1))
                .transition(.opacity.combined(with: .scale(scale: 0.96)))
                .accessibilityIdentifier("scan.tip")
            }
            #if DEBUG
              if !model.modelMode {
                Text(
                  model.perceptionPerformance + "\n" + model.selectionDiagnostics + "\n"
                    + model.pipelineDiagnostics
                ).font(.caption2.monospaced())
                  .padding(.horizontal, 8).padding(.vertical, 4)
                  .background(.black.opacity(0.65), in: Capsule())
                  .allowsHitTesting(false).accessibilityIdentifier("camera.perceptionPerformance")
              }
            #endif
            if !model.answerEntities.isEmpty {
              HStack {
                Spacer()
                Button("Clear all", systemImage: "xmark") { model.clearAnswer() }
                  .font(.caption.weight(.medium)).padding(10)
                  .background(.ultraThinMaterial, in: Capsule())
                  .accessibilityIdentifier("answer.clearAll")
              }
            }
            Spacer()
            if model.simulated || LaunchMode.current.isUITest {
              Text("Simulated").font(.caption).padding(8).background(.black, in: Capsule())
            }
            if !model.cameraReady {
              Label(
                ARCameraView.supportsDevice ? "Camera unavailable" : "LiDAR required",
                systemImage: "camera.fill"
              )
              .font(.callout).padding(12).background(CameraStyle.panel, in: Capsule())
            } else if model.failed {
              if model.modelMode {
                Image(systemName: "exclamationmark.circle").accessibilityLabel(model.failureText)
                  .font(.title2).padding(12).background(CameraStyle.panel, in: Circle())
              } else {
                Label(model.failureText, systemImage: "exclamationmark.circle")
                  .font(.callout).padding(12).background(CameraStyle.panel, in: Capsule())
              }
            }
            if let entity = model.card {
              EntityCard(
                entity: entity, compact: true, pin: model.pinCard,
                ask: {
                  model.card = nil
                  setPressing(true)
                }
              ) { model.card = nil }.padding(.horizontal, 20)
            } else if model.isTalking {
              listening
            }
            if model.usesLiveCapture && !model.capturePhase.isBusy && !model.isTalking
              && model.question.isEmpty && model.card == nil {
              Picker("Scan", selection: $model.modelMode) {
                Image(systemName: "circle.hexagongrid.fill").accessibilityLabel("Splat").tag(false)
                Image(systemName: "cube").accessibilityLabel("Model").tag(true)
              }
              .pickerStyle(.segmented).labelsHidden().frame(width: 132)
              .background(.ultraThinMaterial, in: Capsule()).accessibilityIdentifier("scan.mode")
            }
            if model.card == nil { controls }
          }
          .padding(.horizontal, 20).padding(.top, 8).padding(.bottom, 18)
          .animation(
            LaunchMode.current.isUITest ? Animation?.none : Animation.easeInOut(duration: 0.25),
            value: model.scanGuidance.tip)

        }
      }
      .opacity(trainCapture == nil ? 1 : 0).allowsHitTesting(trainCapture == nil)
      if let directory = model.savedCapture, trainCapture == nil {
        CaptureUploadScreen(
          capture: LocalCapture(directory: directory, upload: nil),
          siteName: model.siteName, siteID: model.siteID, duration: model.captureDuration,
          train: { trainCapture = LocalCapture(directory: directory, upload: nil) },
          onSettings: onSettings, onSite: { showSites = true }, done: model.dismissCapture)
      }
    }
    .overlay {
      if let trainCapture {
        TrainingScreen(capture: trainCapture, registry: registry, camera: model) {
          self.trainCapture = nil
        }
      }
    }
    .foregroundStyle(CameraStyle.text)
    // Give the screen its own AX container instead of overriding every control's ID.
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("camera.screen")
    .keepScreenAwake(model.cameraReady && model.canRecord && model.capturePhase.keepsScreenAwake
      && model.savedCapture == nil && trainCapture == nil && !showSites)
    .toolbar(.hidden, for: .navigationBar)
    .sheet(isPresented: $showSites) { CameraSitePicker(model: model) }
    .task(id: model.latestCapture) { await loadLatestThumbnail() }
    .onChange(of: scenePhase) { _, phase in
      if phase != .active {
        setPressing(false)
        model.suspend()
      }
    }
    .onDisappear {
      setPressing(false)
      model.suspend()
    }
  }

  @ViewBuilder private var cameraSurface: some View {
    if LaunchMode.current.isUITest {
      GeometryReader { geometry in
        // Keep a concrete task host before the asynchronously loaded image exists.
        ZStack {
          CameraStyle.background
          if let fixtureBackground {
            Image(uiImage: fixtureBackground).resizable().scaledToFill()
          }
        }
        .frame(width: geometry.size.width, height: geometry.size.height).clipped()
        .task(id: scenePhase) {
          guard scenePhase == .active else { return }
          if let directory = LaunchMode.current.previewDirectory {
            fixtureBackground = await CapturePreview.image(directory: directory)
          }
          model.beginUITestPreview(size: geometry.size)
        }
      }.ignoresSafeArea()
        .accessibilityElement(children: .ignore).accessibilityLabel("Fixture camera still")
        .accessibilityIdentifier("fixture.still")
      if model.recording, model.previewGeneration > 0,
        let renderer = model.liveSplat as? DefaultLiveSplatRenderer
      {
        FixtureSplatOverlay(renderer: renderer)
          .accessibilityElement(children: .ignore).accessibilityLabel("Static scan preview")
          .accessibilityIdentifier(model.splatEnabled ? "splat.staticPreview" : "scan.mesh")
          .allowsHitTesting(false).ignoresSafeArea()
      }
    } else {
      ARCameraView(isActive: scenePhase == .active, model: model).ignoresSafeArea()
    }
  }

  private func header(at date: Date) -> some View {
    HStack {
      icon("globe.americas", label: "Globe", action: onGlobe)
        .opacity(model.capturePhase.isBusy ? 0 : 1).disabled(model.capturePhase.isBusy)
      Spacer()
      Button {
        if !model.capturePhase.isBusy { showSites = true }
      } label: {
        HStack(spacing: 8) {
          if model.recording {
            Circle().fill(CameraStyle.red).frame(width: 9, height: 9)
            Text(CapturePhase.time(model.capturePhase.elapsed(at: date))).monospacedDigit()
          } else if model.capturePhase.isBusy {
            CameraActivityIndicator(tint: CameraStyle.teal)
          } else {
            Image(systemName: "mappin.and.ellipse").foregroundStyle(CameraStyle.teal)
            if let name = model.siteName { Text(name).lineLimit(1) }
          }
        }
        .font(.system(size: 13, weight: .medium)).padding(.horizontal, 12).frame(height: 44)
        .background(.black.opacity(0.55), in: Capsule())
      }
      .disabled(model.capturePhase.isBusy)
      .accessibilityLabel(
        model.recording
          ? "Recording, \(CapturePhase.time(model.capturePhase.elapsed(at: date)))"
          : model.siteName ?? "Choose site")
      Spacer()
      icon("gearshape", label: "Settings", action: onSettings)
        .opacity(model.recording ? 0 : 1).disabled(model.recording)
    }
  }

  private var controls: some View {
    GeometryReader { geometry in
      ZStack {
        Button {
          onCaptures?()
        } label: {
          ZStack {
            if let latestThumbnail {
              Image(uiImage: latestThumbnail).resizable().scaledToFill()
            } else {
              CameraStyle.panel
            }
            Image(systemName: "square.grid.2x2").font(.system(size: 23))
          }
          .frame(width: 52, height: 52).clipShape(RoundedRectangle(cornerRadius: 14))
          .overlay(RoundedRectangle(cornerRadius: 14).stroke(.white.opacity(0.85), lineWidth: 2))
        }.accessibilityLabel("Captures").accessibilityIdentifier("home.captures").disabled(
          onCaptures == nil || model.capturePhase.isBusy
        )
        .opacity(model.capturePhase.isBusy || model.isTalking || !model.question.isEmpty ? 0 : 1)
        .position(x: 34, y: 42)
        Button(action: model.toggleRecording) {
          ZStack {
            if model.recording && model.modelMode {
              Circle().stroke(.white.opacity(0.2), lineWidth: 4)
              Circle().trim(from: 0, to: min(1, CGFloat(model.stillCount) / CGFloat(CaptureManifest.minimumModelStills)))
                .stroke(CameraStyle.teal, style: StrokeStyle(lineWidth: 4, lineCap: .round))
                .rotationEffect(.degrees(-90))
            } else {
              ScanCoverageRing(
                sectors: model.recording ? model.scanGuidance.completedSectors : 0,
                recording: model.recording)
            }
            if model.recording {
              RoundedRectangle(cornerRadius: 8).fill(CameraStyle.red).frame(width: 32, height: 32)
            } else if model.capturePhase.isBusy {
              CameraActivityIndicator(tint: CameraStyle.red)
            } else {
              Circle().fill(CameraStyle.red).frame(width: 62, height: 62)
            }
          }.frame(width: 84, height: 84)
        }
        .accessibilityLabel(model.recording ? "Stop scan" : "Start scan")
        .accessibilityValue(
          model.recording
            ? model.modelMode ? "\(model.stillCount) stills" : "Viewpoints \(Int(model.scanGuidance.fraction * 100)) percent, \(model.scanGuidance.tip?.rawValue ?? "Scanning")"
            : ""
        )
        .accessibilityIdentifier(model.recording ? "scan.stop" : "home.record")
        .disabled(
          !model.cameraReady || !model.canRecord
            || (!model.recording && model.capturePhase.isBusy)
        )
        .opacity(model.isTalking || !model.question.isEmpty ? 0 : 1)
        .allowsHitTesting(!model.isTalking && model.question.isEmpty)
        .position(x: geometry.size.width / 2, y: 42)
        if !model.question.isEmpty && !model.isTalking {
          answer.frame(width: max(44, geometry.size.width - 88))
            .position(x: (geometry.size.width - 88) / 2, y: 42)
        }
        if model.modelMode && model.recording {
          icon("camera.shutter.button.fill", label: "Shutter", action: model.shutter)
            .symbolEffect(.bounce, value: model.stillCount)
            .position(x: geometry.size.width - 36, y: 42)
        }
        // Keep the same gesture host alive when Listening moves the microphone.
        microphone(size: 56).scaleEffect(model.isTalking ? 80.0 / 56 : 1)
          .opacity(model.capturePhase.isBusy ? 0 : 1)
          .allowsHitTesting(!model.capturePhase.isBusy)
          .position(x: model.isTalking ? geometry.size.width / 2 : geometry.size.width - 36, y: 42)

      }
    }.frame(height: 84).padding(.top, 20).buttonStyle(.plain)
  }

  private var listening: some View {
    VStack(spacing: 24) {
      Text(
        model.transcript.isEmpty
          ? (model.preparingVoice ? "Preparing voice" : "Listening") : model.transcript
      )
      .font(.system(size: 24, weight: .medium)).multilineTextAlignment(.center)
      .padding(.horizontal, 12)
      CameraTimeline(waveform: true) { date in
        HStack(spacing: 5) {
          ForEach(0..<14) { i in
            let index: Double = Double(i)
            let time: Double = date.timeIntervalSinceReferenceDate * 4
            let phase: Double = time + index
            let amplitude: Double = 28 * abs(sin(phase))
            let height: CGFloat = CGFloat(10 + amplitude)
            Capsule().fill(CameraStyle.amber).frame(
              width: 5, height: height)
          }
        }.frame(height: 40)
      }.accessibilityLabel("Listening")
      Text("Release to ask").font(.caption).foregroundStyle(CameraStyle.muted)
    }.padding(.bottom, 12)
  }

  private var answer: some View {
    HStack(spacing: 12) {
      if model.answering {
        CameraActivityIndicator(tint: CameraStyle.amber)
        VStack(alignment: .leading, spacing: 4) {
          Text(model.question).font(.system(size: 15, weight: .medium)).lineLimit(2)
          if model.answerConnecting { Text("Connecting…").font(.caption) }
        }
      } else {
        Button(action: model.replayAnswer) {
          Label(
            model.answerText.isEmpty ? "No answer" : model.answerText,
            systemImage: "speaker.wave.2.fill"
          ).font(.system(size: 17, weight: .semibold)).lineLimit(3)
        }.accessibilityLabel("Replay answer: \(model.answerText)")
      }
      Button {
        model.clearAnswer()
      } label: {
        Image(systemName: "xmark").frame(width: 44, height: 44)
      }
      .accessibilityLabel("Dismiss answer")
    }
    .padding(.leading, 18).padding(.vertical, 4).background(.black.opacity(0.8), in: Capsule())
  }

  private func microphone(size: CGFloat) -> some View {
    Image(systemName: "mic.fill").font(.system(size: size == 80 ? 30 : 24))
      .foregroundStyle(CameraStyle.background).frame(width: size, height: size)
      .background(CameraStyle.amber, in: Circle())
      .overlay(
        Circle().stroke(CameraStyle.amber.opacity(model.isTalking ? 0.25 : 0), lineWidth: 10)
      )
      .contentShape(Circle())
      .gesture(
        DragGesture(minimumDistance: 0).onChanged { _ in setPressing(true) }
          .onEnded { _ in setPressing(false) }
      )
      .accessibilityLabel(model.isTalking ? "Release to ask" : "Hold to ask")
      .accessibilityIdentifier("ask.microphone")
      .accessibilityAddTraits(.isButton)
      .accessibilityAction { setPressing(!isPressing) }
      .allowsHitTesting(model.cameraReady && scenePhase == .active)
  }

  private func icon(_ symbol: String, label: String, action: (() -> Void)?) -> some View {
    Button {
      action?()
    } label: {
      Image(systemName: symbol).font(.system(size: 20)).frame(width: 44, height: 44)
        .background(.black.opacity(0.55), in: Circle())
    }.accessibilityLabel(label).accessibilityIdentifier("home.\(label.lowercased())").disabled(
      action == nil)
  }

  private func setPressing(_ value: Bool) {
    guard value != isPressing else { return }
    if value && (!model.cameraReady || scenePhase != .active) { return }
    isPressing = value
    if value { model.beginTalking() } else { model.endTalking() }
  }

  private func loadLatestThumbnail() async {
    var directory = model.latestCapture
    if directory == nil {
      let root = LaunchMode.current.captureRoot
      directory = try? await Task.detached {
        try LocalCapture.list(at: root).max { left, right in
          let a = try? left.directory.resourceValues(forKeys: [.creationDateKey]).creationDate
          let b = try? right.directory.resourceValues(forKeys: [.creationDateKey]).creationDate
          return (a ?? .distantPast) < (b ?? .distantPast)
        }?.directory
      }.value
    }
    guard let directory else { return }
    latestThumbnail = await CapturePreview.image(directory: directory)
  }
}

@MainActor private struct CaptureUploadScreen: View {
  let capture: LocalCapture
  let siteName: String?
  let siteID: UUID?
  let duration: TimeInterval
  let train: () -> Void
  let onSettings: (() -> Void)?
  let onSite: () -> Void
  let done: () -> Void
  @State private var preview: UIImage?
  @State private var replay = false
  @State private var queue = CaptureUploadQueue.shared
  @Environment(\.scenePhase) private var scenePhase
  private var state: UploadState? { queue.states[capture.id] }
  private var issue: String? { queue.issues[capture.id] }
  private var transfer: UploadPresentation {
    queue.presentation(for: capture, backgrounded: scenePhase == .background)
  }

  var body: some View {
    ZStack {
      Color.black.opacity(0.62).ignoresSafeArea()
      VStack(spacing: 20) {
        Button {
          replay = true
        } label: {
          ZStack(alignment: .bottomTrailing) {
            Group {
              if let preview {
                Image(uiImage: preview).resizable().scaledToFill()
              } else {
                CameraStyle.background.overlay { Image(systemName: "photo").font(.largeTitle) }
              }
            }.frame(height: 220).frame(maxWidth: .infinity).clipped()
            Image(systemName: "arrow.counterclockwise").frame(width: 44, height: 44)
              .background(.black.opacity(0.6), in: Circle()).padding(10)
          }.clipShape(RoundedRectangle(cornerRadius: 18))
        }.accessibilityLabel("Replay capture")
        HStack(spacing: 16) {
          UploadIndicator(upload: transfer)
            .accessibilityIdentifier(transfer.phase == .stored ? "upload.complete" : "upload.progress")
          if transfer.canRetry, let issue {
            Button {
              if issue == "Sign in" { onSettings?() }
              else if issue == "Location needed" { onSite() }
              else { Task { await upload() } }
            } label: {
              Image(systemName: issue == "Sign in" ? "person.crop.circle" :
                (issue == "Location needed" ? "location.slash" : "arrow.clockwise"))
                .frame(width: 44, height: 44)
            }.accessibilityLabel(issue).disabled(issue == "Sign in" && onSettings == nil)
          }
          VStack(alignment: .leading, spacing: 3) {
            Text(siteName ?? "Capture").font(.system(size: 17, weight: .semibold)).lineLimit(1)
            if !capture.isModel {
              Text(CapturePhase.time(duration)).font(.system(size: 13, design: .monospaced))
                .foregroundStyle(CameraStyle.muted)
            }
            if state?.jobID != nil {
              ProgressView()
            }
          }
          Spacer(minLength: 0)
        }
        if capture.canTrainSplat {
          Button(action: train) {
            Label("Train on phone", systemImage: "sparkles")
              .font(.headline).frame(maxWidth: .infinity).frame(height: 56)
              .background(CameraStyle.teal, in: RoundedRectangle(cornerRadius: 14))
              .foregroundStyle(CameraStyle.background)
          }.accessibilityIdentifier(TrainingID.start)
        }
        Button(action: done) {
          Text("Done").font(.system(size: 16, weight: .semibold)).foregroundStyle(
            CameraStyle.background
          )
          .frame(maxWidth: .infinity).frame(height: 52)
          .background(CameraStyle.amber, in: RoundedRectangle(cornerRadius: 14))
        }.accessibilityIdentifier("upload.done")
      }
      .padding(20).background(CameraStyle.panel, in: RoundedRectangle(cornerRadius: 28))
      .padding(.horizontal, 24)
    }
    .buttonStyle(.plain)
    .task {
      preview = await CapturePreview.image(directory: capture.directory)
      await upload()
    }
    .task(id: scenePhase) {
      // Background PUT notifications can be coalesced. Reconcile the durable
      // state while the post-scan sheet is visible, including after a wake.
      if LaunchMode.current.isUITest { return }
      guard scenePhase == .active else { return }
      while !Task.isCancelled && state?.uploadComplete != true {
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
        await queue.refresh(capture, reconcile: true)
      }
    }
    .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await upload() } } }
    .onChange(of: siteID) { _, _ in Task { await upload() } }
    .sheet(isPresented: $replay) { CaptureReplay(directory: capture.directory) }
  }
  private func upload() async { await queue.enqueue(capture, siteName: siteName, siteID: siteID) }
}

@MainActor private struct CaptureReplay: View {
  let directory: URL
  @Environment(\.dismiss) private var dismiss
  @State private var player: AVPlayer?
  @State private var still: UIImage?
  var body: some View {
    Group {
      if LaunchMode.current.isUITest || !LocalCapture(directory: directory, upload: nil).hasVideo {
        if let still { Image(uiImage: still).resizable().scaledToFit() }
      } else {
        VideoPlayer(player: player)
      }
    }.ignoresSafeArea()
      .overlay(alignment: .topTrailing) {
        Button {
          dismiss()
        } label: {
          Image(systemName: "xmark").frame(width: 44, height: 44).background(.black, in: Circle())
        }
        .accessibilityLabel("Close replay").padding()
      }
      .task {
        if LaunchMode.current.isUITest || !LocalCapture(directory: directory, upload: nil).hasVideo {
          still = await CapturePreview.image(directory: directory)
        } else {
          player = AVPlayer(url: directory.appendingPathComponent("rgb.mov"))
          player?.play()
        }
      }
      .onDisappear {
        player?.pause()
        player = nil
      }
  }
}

@MainActor private struct CameraSitePicker: View {
  let model: CameraModel
  @Environment(\.dismiss) private var dismiss
  @State private var sites: [GlobeSite] = []
  @State private var loading = true
  @State private var failed = false
  var body: some View {
    NavigationStack {
      List {
        Button("Use GPS") {
          model.chooseSite(id: nil, name: nil)
          dismiss()
        }
        .frame(minHeight: 44)
        if loading { CameraActivityIndicator(tint: CameraStyle.teal).accessibilityLabel("Loading sites") }
        if failed { Label("Sites unavailable", systemImage: "wifi.exclamationmark") }
        ForEach(sites) { site in
          Button(site.name) {
            model.chooseSite(id: site.id, name: site.name)
            dismiss()
          }
          .frame(minHeight: 44)
        }
      }
      .navigationTitle("Site").navigationBarTitleDisplayMode(.inline)
      .toolbar {
        ToolbarItem(placement: .cancellationAction) {
          Button {
            dismiss()
          } label: {
            Image(systemName: "xmark").frame(width: 44, height: 44)
          }
          .accessibilityLabel("Close sites")
        }
      }
      .task {
        defer { loading = false }
        if LaunchMode.current.isUITest {
          sites = (try? await FakeGlobeDataSource().sites()) ?? []
          return
        }
        guard let root = ServiceConfiguration(defaults: .standard).apiRoot else {
          failed = true
          return
        }
        do { sites = try await APIGlobeDataSource(baseURL: root).sites() } catch { failed = true }
      }
    }.tint(CameraStyle.amber).presentationDetents([.medium, .large])
  }
}

/// Even transient fixture work must not keep XCTest waiting on a spinning animation.
@MainActor private struct CameraActivityIndicator: View {
  let tint: Color
  var body: some View {
    if LaunchMode.current.isUITest {
      Image(systemName: "hourglass").foregroundStyle(tint)
    } else {
      ProgressView().tint(tint)
    }
  }
}

/// Each segment is one completed 15° viewpoint sector, independent of phone heading.
private struct ScanCoverageRing: View {
  let sectors: UInt32
  let recording: Bool
  @Environment(\.accessibilityReduceMotion) private var reduceMotion

  var body: some View {
    ZStack {
      Circle().stroke(.white.opacity(recording ? 0.2 : 0.9), lineWidth: 4)
      if recording {
        ForEach(0..<CoverageHash.sectorCount, id: \.self) { sector in
          sectorArc(sector)
        }
        .rotationEffect(.degrees(-90))
      }
    }
    .frame(width: 79, height: 79)
    .animation(
      reduceMotion || LaunchMode.current.isUITest
        ? Animation?.none : Animation.easeInOut(duration: 0.5), value: sectors)
    .accessibilityHidden(true)
  }

  /// One sector of the ring, with typed values: inline mixed-type arithmetic inside the
  /// ForEach is the kind of expression that times out Xcode's type checker.
  private func sectorArc(_ sector: Int) -> some View {
    let count: Double = Double(CoverageHash.sectorCount)
    let start: Double = Double(sector) / count + 0.004
    let end: Double = Double(sector + 1) / count - 0.004
    let filled: Bool = sectors & (UInt32(1) << UInt32(sector)) != 0
    let colour: Color = filled ? CameraStyle.teal : Color.white.opacity(0.13)
    let glow: Color = filled ? CameraStyle.teal.opacity(0.35) : Color.clear
    return Circle().trim(from: start, to: end)
      .stroke(colour, style: StrokeStyle(lineWidth: 4, lineCap: .round))
      .shadow(color: glow, radius: 4)
  }
}

/// The fixture clock creates no repeating schedule.
private struct CameraTimeline<Content: View>: View {
  var waveform = false
  @ViewBuilder let content: (Date) -> Content
  var body: some View {
    if LaunchMode.current.isUITest {
      content(LaunchMode.current.date())
    } else if waveform {
      TimelineView(.animation(minimumInterval: 0.15)) { content($0.date) }
    } else {
      TimelineView(.periodic(from: .now, by: 0.25)) { content($0.date) }
    }
  }
}
