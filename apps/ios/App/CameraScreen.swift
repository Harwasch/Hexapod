import ARAnswer
import AVFoundation
import AVKit
import CoreLocation
import MapKit
import Capture
import Globe
import LiveSplat
import LiveLink
import SwiftUI
import UIKit
import Upload

private typealias CameraStyle = HexStyle

/// Navigation belongs to HomeScreen; the camera remains the full-bleed home surface.
@MainActor struct CameraScreen: View {
  @Environment(\.scenePhase) private var scenePhase
  @State private var model: CameraModel
  @State private var flash = false
  @State private var area: AreaCapture?
  @State private var permission = AVCaptureDevice.authorizationStatus(for: .video)
  @State private var visible = true
  @State private var cameraAttempt = 0
  @State private var openedCamera = false
  private var needsCameraEntry: Bool {
    !LaunchMode.current.isUITest && !openedCamera && !usesArea
  }
  @Environment(\.accessibilityReduceMotion) private var reduced
  @AppStorage(ModelEngine.key) private var engineName = ModelEngine.triangles.rawValue
  private var engine: ModelEngine { ModelEngine.resolve(engineName) }
  private var allowed: Bool { !model.usesLiveCapture || LaunchMode.current.isUITest || permission == .authorized }
  private var building: Bool { ModelQueue.shared.active != nil }
  private var busyArea: Bool { area?.session != nil || area?.saving == true }
  private var usesArea: Bool { model.usesLiveCapture && model.modelMode && engine == .area }
  private func openCamera() {
    guard !model.usesLiveCapture || ARCameraView.supportsDevice else {
      model.reportUnavailable()
      return
    }
    openedCamera = true
  }

  private func record() {
    if building {
      ModelQueue.shared.environment(camera: true)
      if allowed && !usesArea { openCamera() }
      return
    }
    if !allowed {
      if permission == .notDetermined {
        Task {
          let granted = await AVCaptureDevice.requestAccess(for: .video)
          permission = AVCaptureDevice.authorizationStatus(for: .video)
          if granted { record() } else { model.scanRequested = false }
        }
      } else { openSettings() }
      return
    }
    if needsCameraEntry { openCamera(); model.scanRequested = openedCamera; return }
    if model.failed && !model.cameraReady && !usesArea { cameraAttempt += 1; return }
    model.scanRequested = false
    if usesArea {
      guard ModelCapabilities.available(.area) else { return }
      ModelQueue.shared.environment(camera: true)
      let owner = area ?? AreaCapture()
      area = owner
      owner.start(model: model)
    } else { model.toggleRecording() }
  }

  private func openSettings() {
    if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
  }
  @State private var isPressing = false
  @State private var fixtureAnswered = false
  // Voice, the Splat/Mesh switch and the per-Stop quality sheet live in Settings, off by default.
  @AppStorage(ScanPreferences.voice) private var voiceEnabled = false
  @AppStorage(CameraExtras.mode) private var modeSwitch = false
  @AppStorage(CameraExtras.qualitySheet) private var askQuality = false
  @AppStorage(ScanPreferences.stream) private var streamEnabled = true
  @State private var showSites = false
  @State private var cloudBuild: CaptureRow?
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
      if model.savedCapture == nil && trainCapture == nil {
        VStack(spacing: 0) {
          LinearGradient(colors: [HexStyle.shade.opacity(0.8), .clear], startPoint: .top, endPoint: .bottom)
            .frame(height: model.recording ? 150 : 160)
          Spacer()
          if !model.recording {
            LinearGradient(colors: [.clear, HexStyle.shade.opacity(0.9)], startPoint: .top, endPoint: .bottom)
              .frame(height: 240)
          }
        }.ignoresSafeArea().allowsHitTesting(false)
      }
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
      if model.recording && model.modelMode && !showPrompt {
        ZStack {
          Circle().stroke(.white.opacity(0.9), lineWidth: 1.3).frame(width: 25, height: 25)
          if model.blurred { Circle().stroke(HexStyle.amber, lineWidth: 2).frame(width: 33, height: 33) }
          if flash { Circle().fill(HexStyle.teal).frame(width: 9, height: 9) }
        }.allowsHitTesting(false)
          .onChange(of: model.stillCount) { old, count in
            guard count > old else { return }
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            flash = true
            Task { @MainActor in
              try? await Task.sleep(for: .milliseconds(100))
              withAnimation(reduced ? nil : .easeOut(duration: 0.18)) { flash = false }
            }
          }
      }
      if trainCapture == nil && cloudBuild == nil && !busyArea && model.savedCapture == nil {
        CameraTimeline { date in cameraControls(date) }
      }
      if let area, let session = area.session {
        AreaSurface(owner: area, session: session)
      } else if area?.saving == true {
        CameraStyle.background.ignoresSafeArea().overlay { ProgressView() }
      }
      if let directory = model.savedCapture, trainCapture == nil {
        let capture = LocalCapture(directory: directory, upload: nil)
        if capture.canTrainSplat {
          ScanQualitySheet(capture: capture, siteName: model.siteName, siteID: model.siteID,
            onSettings: onSettings, onSite: { showSites = true }, resume: model.resumeScan,
            automatic: !askQuality) { build in
            model.placeName = ScanVisit.read(directory)?.name
            model.observing = model.usesLiveCapture
            model.dismissCapture()
            if build.quality == .fast { trainCapture = capture }
            else { cloudBuild = CaptureRow(capture) }
          }.id(directory)
        } else {
          CaptureUploadScreen(
            capture: capture,
            siteName: model.siteName, siteID: model.siteID, duration: model.captureDuration,
            train: { trainCapture = capture },
            onSettings: onSettings, onSite: { showSites = true }, done: model.dismissCapture,
            leave: {
              model.requestedPlace = capture.id
              model.dismissCapture()
              onCaptures?()
            })
        }
      }
    }
    .overlay {
      if let cloudBuild {
        CloudBuildScreen(row: cloudBuild, quality: cloudBuild.visit?.quality ?? .high,
          close: { self.cloudBuild = nil },
          open: {
            model.requestedPlace = cloudBuild.id
            self.cloudBuild = nil
            onCaptures?()
          })
      } else if let trainCapture {
        TrainingScreen(capture: trainCapture, registry: registry, camera: model, quickBuild: model.savedCapture == nil) {
          self.trainCapture = nil
          if model.scanRequested && model.cameraReady { record() }
        }
      }
    }
    .foregroundStyle(CameraStyle.text)
    // Give the screen its own AX container instead of overriding every control's ID.
    .accessibilityElement(children: .contain)
    .accessibilityIdentifier("camera.screen")
    .keepScreenAwake(model.cameraReady && model.canRecord && (model.capturePhase.keepsScreenAwake || model.observing)
      && model.savedCapture == nil && trainCapture == nil && !showSites)
    .toolbar(.hidden, for: .navigationBar)
    .statusBarHidden()
    .task(id: model.recording) {
      if model.recording { await model.followFrameCount() }
      else { fixtureAnswered = false }
    }
    .onChange(of: model.scanRequested) { _, requested in
      // A pairing link can arrive while the camera is already on screen.
      if requested && model.scanRequested && visible && !model.capturePhase.isBusy && !busyArea &&
        trainCapture == nil && cloudBuild == nil && (model.cameraReady || needsCameraEntry || !allowed) {
        record()
      }
    }
    .onChange(of: model.cameraReady) { _, ready in
      if ready && visible && model.scanRequested && !model.capturePhase.isBusy { record() }
    }
    .sheet(isPresented: $showSites) { CameraSitePicker(siteID: model.siteID) { model.chooseSite(id: $0, name: $1) } }
    .task(id: model.latestCapture) {
      if let directory = model.latestCapture {
        if !LaunchMode.current.isUITest {
          UserDefaults.standard.set(directory.lastPathComponent, forKey: "hex.latestScan")
        }
        latestThumbnail = await CapturePreview.image(directory: directory)
      }
    }
    .task(id: openedCamera) {
      guard openedCamera, model.latestCapture == nil,
        let key = UserDefaults.standard.string(forKey: "hex.latestScan"), UUID(uuidString: key) != nil
      else { return }
      let url = CaptureRow.root.appendingPathComponent(key)
      if FileManager.default.fileExists(atPath: url.appendingPathComponent("manifest.json").path) {
        model.latestCapture = url
      }
    }
    .onAppear {
      visible = true
      model.requestedPlace = nil
      permission = AVCaptureDevice.authorizationStatus(for: .video)
      if model.scanRequested && (building || needsCameraEntry || usesArea || model.cameraReady || !allowed) { record() }
    }
    .onChange(of: scenePhase) { _, phase in
      if phase == .active { permission = AVCaptureDevice.authorizationStatus(for: .video) }
      if phase == .background {
        setPressing(false)
        if !model.usesLiveCapture || !model.capturePhase.preservesSession { model.suspend() }
      }
    }
    .onDisappear {
      model.scanRequested = false
      visible = false
      if !model.capturePhase.isBusy && !busyArea { ModelQueue.shared.environment(camera: false) }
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
        .accessibilityIdentifier(fixtureBackground == nil ? "fixture.loading" : "fixture.still")
      if model.recording, model.previewGeneration > 0,
        let renderer = model.liveSplat as? DefaultLiveSplatRenderer
      {
        FixtureSplatOverlay(renderer: renderer)
          .accessibilityElement(children: .ignore).accessibilityLabel("Static scan preview")
          .accessibilityIdentifier(model.splatEnabled ? "splat.staticPreview" : "scan.mesh")
          .allowsHitTesting(false).ignoresSafeArea()
      }
    } else {
      if needsCameraEntry && !busyArea && model.savedCapture == nil {
        Button {
          if allowed { openCamera() }
          else if permission == .notDetermined {
            Task {
              if await AVCaptureDevice.requestAccess(for: .video) {
                permission = .authorized
                openCamera()
              }
            }
          } else { openSettings() }
        } label: {
          HexStyle.background.contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityLabel("Open camera")
      }
      if allowed && !needsCameraEntry && !busyArea && !usesArea &&
        visible && !building && !(model.modelMode && model.savedCapture != nil) &&
        (!model.usesLiveCapture || ARCameraView.supportsDevice) {
        // ARKit suspends camera access itself. Keep the same session and writer
        // through transient inactivity. Explicit dismissal still tears down both.
        ARCameraView(isActive: scenePhase == .active || (model.usesLiveCapture && model.capturePhase.preservesSession),
          model: model).id(cameraAttempt).ignoresSafeArea()
      }
      if (!allowed || building || !model.cameraReady), let latestThumbnail {
        Image(uiImage: latestThumbnail).resizable().scaledToFill().blur(radius: 28)
          .opacity(0.4).ignoresSafeArea().allowsHitTesting(false)
      }
    }
  }

  private var recordingChip: RecordingChip {
    let launch = LaunchMode.current
    var streaming = RoomActivity.shared.streaming
    if launch.usesFixtureProviders { streaming = !launch.reconnecting }
    else if RoomActivity.shared.scanID != nil && streamEnabled && CaptureUploadQueue.shared.offline {
      streaming = false
    }
    return RecordingChip(phase: model.capturePhase, streaming: streaming)
  }

  private var coverage: Double {
    if LaunchMode.current.usesFixtureProviders { return LaunchMode.current.reconnecting ? 0.78 : 0.64 }
    return model.modelMode ? model.surfaceCredit : model.scanGuidance.fraction
  }

  private var showPrompt: Bool {
    model.recording && !model.capturePhase.isPaused &&
      (PlacePrompt.shared.thumbnail != nil || (LaunchMode.current.showPlace && !fixtureAnswered))
  }

  private func cameraControls(_ date: Date) -> some View {
    ZStack {
      if showPrompt {
        HexStyle.shade.opacity(0.45)
        VStack(spacing: 0) {
          timer(date)
          Spacer()
          PlaceChoice(thumbnail: PlacePrompt.shared.thumbnail.flatMap { UIImage(data: $0) } ?? fixtureBackground,
            overlay: PlacePrompt.shared.offer?.overlay.flatMap { UIImage(data: $0) },
            name: RoomActivity.shared.suggestionName ?? model.siteName ?? "Places",
            autoJoin: PlacePrompt.shared.offer?.autoJoin
              ?? (LaunchMode.current.showPlace ? PlaceAdmission.autoJoinSeconds : nil)) { existing in
              fixtureAnswered = true
              PlacePrompt.shared.choose(existing)
            }
        }.padding(.top, 58)
      } else {
        VStack(spacing: 0) {
          if model.recording { scanHeader(date) }
          else { homeHeader.disabled(model.capturePhase.isBusy) }
          Spacer()
          if !model.answerEntities.isEmpty {
            Button { model.clearAnswer() } label: { RoundIcon(symbol: "xmark") }
              .accessibilityLabel("Clear all").accessibilityIdentifier("answer.clearAll")
          }
          if let entity = model.card {
            EntityCard(entity: entity, compact: true, pin: model.pinCard, ask: {
              model.card = nil
              setPressing(true)
            }) { model.card = nil }.padding(.horizontal, 20)
          } else {
            if model.isTalking { listening }
            if modeSwitch && !model.capturePhase.isBusy && !model.isTalking && model.question.isEmpty {
              ScanModePill(mesh: $model.modelMode)
                .accessibilityElement(children: .contain).accessibilityIdentifier("scan.mode")
                .padding(.bottom, 22)
            }
            controls
          }
        }.padding(.top, 58).padding(.bottom, 40)
        if model.recording, recordingChip != .reconnecting, recordingChip != .paused,
          let tip = model.scanGuidance.tip {
          Image(systemName: tip == .around ? "chevron.left" : tip.symbol)
            .font(.system(size: 17, weight: .semibold)).frame(width: 44, height: 44)
            .cameraGlass(0.6).accessibilityLabel(tip.rawValue).accessibilityIdentifier("scan.tip")
            .frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 24).offset(y: 20)
        }
      }
    }
    .overlay(alignment: .top) {
      if model.simulated || LaunchMode.current.isUITest { SimulatedTag().padding(.top, 112) }
    }
    .buttonStyle(.plain).ignoresSafeArea()
  }

  private var homeHeader: some View {
    HStack(spacing: 12) {
      Button { onSettings?() } label: {
        ScanSymbol.settings.icon(20).frame(width: 44, height: 44).cameraGlass(0.5)
      }.accessibilityLabel("Settings").accessibilityIdentifier("home.settings").disabled(onSettings == nil)
      Spacer(minLength: 0)
      Button { onCaptures?() } label: {
        HStack(spacing: 8) {
          ScanSymbol.pin.icon(16).foregroundStyle(HexStyle.teal)
          Text(model.placeName ?? model.siteName ?? "Places").font(.inter(15)).lineLimit(1).minimumScaleFactor(0.75)
        }.padding(.horizontal, 16).frame(minHeight: 44).cameraGlass(0.5)
      }.accessibilityIdentifier("home.place")
        .contextMenu { Button("Choose site", systemImage: "map") { showSites = true } }
        .accessibilityAction(named: "Choose site") { showSites = true }
      Spacer(minLength: 0)
      // The globe moved to Settings. Keep the place chip centred.
      Color.clear.frame(width: 44, height: 44)
    }.padding(.horizontal, 20)
  }

  private func timer(_ date: Date) -> some View {
    ScanTimer(elapsed: showPrompt && LaunchMode.current.showPlace ? 3 : model.capturePhase.elapsed(at: date))
  }

  private func scanHeader(_ date: Date) -> some View {
    HStack(spacing: 6) {
      switch recordingChip {
      case .live: LiveBadge().accessibilityIdentifier("scan.live")
      case .reconnecting, .paused:
        let paused = recordingChip == .paused
        Image(systemName: paused ? "pause.fill" : "wifi.slash")
          .font(.system(size: 18)).foregroundStyle(HexStyle.muted)
          .frame(width: 48, height: 44).cameraGlass()
          .accessibilityLabel(paused ? "Scan paused" : "Live paused, recording continues")
          .accessibilityIdentifier(paused ? "scan.paused" : "scan.reconnecting")
      case .hidden: Color.clear.frame(width: 44, height: 44)
      }
      Spacer(minLength: 0)
      timer(date)
      Spacer(minLength: 0)
      ScanArc(fraction: coverage, diameter: 26, stroke: 4, color: HexStyle.teal)
        .frame(width: 44, height: 44).cameraGlass(0.6)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Coverage \(Int(coverage * 100)) percent")
    }.padding(.horizontal, 20)
  }

  private var controls: some View {
    ZStack {
      if model.question.isEmpty && !model.isTalking {
        recordButton
      } else if !model.isTalking {
        answer.padding(.trailing, 68)
      }
      HStack {
        if !model.capturePhase.isBusy && !model.isTalking && model.question.isEmpty {
          Button { onCaptures?() } label: {
            HexStyle.panel.frame(width: 56, height: 56)
              .overlay {
                if let image = latestThumbnail ?? fixtureBackground {
                  Image(uiImage: image).resizable().scaledToFill()
                } else { Image(systemName: "square.grid.2x2").font(.title3) }
              }.clipShape(RoundedRectangle(cornerRadius: 16))
              .overlay(RoundedRectangle(cornerRadius: 16).stroke(.white.opacity(0.9), lineWidth: 2))
              .overlay(alignment: .topTrailing) {
                if model.capturePhase.archiveFailed {
                  Image(systemName: "exclamationmark.circle.fill").foregroundStyle(HexStyle.red)
                    .background(HexStyle.background, in: Circle()).accessibilityLabel("Scan failed")
                } else if model.failed && !model.cameraReady {
                  Image(systemName: "camera.fill").foregroundStyle(HexStyle.amber)
                }
              }
          }.accessibilityLabel(model.capturePhase.archiveFailed ? "Scan failed, Places" : "Places")
            .accessibilityIdentifier("home.captures")
        }
        Spacer()
        if model.recording {
          if model.modelMode || (recordingChip != .reconnecting && recordingChip != .paused) {
            stills
          }
        } else if !model.capturePhase.isBusy && voiceEnabled {
          if model.failed && model.failureText == "Voice unavailable"
            && AVAudioApplication.shared.recordPermission == .denied {
            Button(action: openSettings) { RoundIcon(symbol: "mic.slash") }
              .accessibilityLabel("Microphone settings")
          } else {
            microphone(size: 56).scaleEffect(model.isTalking && !reduced ? 1.25 : 1)
          }
        }
      }
    }.frame(height: 88).padding(.horizontal, 36)
  }

  private var recordButton: some View {
    Button(action: record) {
      if model.capturePhase.isBusy && !model.recording {
        CameraActivityIndicator(tint: HexStyle.teal).frame(width: 88, height: 88)
      } else {
        RecordMark(stopping: model.recording)
      }
    }
    .accessibilityLabel(building ? "Pause model and open camera" : !allowed ? "Allow camera" :
      model.recording ? "Stop scan" : "Start scan")
    .accessibilityValue(model.recording ? "\(Int(coverage * 100)) percent" : "")
    .accessibilityIdentifier(model.recording ? "scan.stop" : "home.record")
    .disabled(!building && allowed && !needsCameraEntry && !model.recording &&
      (model.capturePhase.isBusy || !model.canRecord || (!usesArea && !model.cameraReady && !model.failed)
        || (model.modelMode && model.usesLiveCapture && !ModelCapabilities.available(engine))))
  }

  @ViewBuilder private var stills: some View {
    let count = LaunchMode.current.usesFixtureProviders ? 214 : model.stillCount
    let tile = FrameTile(count: count, shutter: model.modelMode)
    if model.modelMode {
      Button { model.shutter() } label: { tile }
        .accessibilityLabel("Shutter, \(count) stills").disabled(model.capturePhase.isPaused)
    } else {
      tile.accessibilityElement(children: .ignore).accessibilityLabel("\(count) frames")
    }
  }

  private var listening: some View {
    VStack(spacing: 24) {
      if model.preparingVoice { ProgressView() }
      Text(model.transcript)
      .font(.system(size: 24, weight: .medium)).multilineTextAlignment(.center)
      .padding(.horizontal, 12)
      CameraTimeline(waveform: !reduced) { _ in
        let samples = model.waveform
        HStack(spacing: 5) {
          ForEach(samples.indices, id: \.self) { i in
            let height: CGFloat = reduced ? 8 : 6 + CGFloat(samples[i]) * 32
            Capsule().fill(CameraStyle.amber).frame(
              width: 5, height: height)
          }
        }.frame(height: 40)
      }.accessibilityLabel("Listening")

    }.padding(.bottom, 12)
  }

  private var answer: some View {
    HStack(spacing: 12) {
      if model.answering {
        CameraActivityIndicator(tint: CameraStyle.amber)
        VStack(alignment: .leading, spacing: 4) {
          Text(model.question).font(.system(size: 15, weight: .medium)).lineLimit(2)

        }
      } else {
        Button(action: model.replayAnswer) {
          Label(
            model.answerText,
            systemImage: model.answerText.isEmpty ? "waveform.slash" : "speaker.wave.2.fill"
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
    let unavailable = model.failed && model.failureText == "Voice unavailable"
    return Image(systemName: unavailable ? "mic.slash" : "mic").font(.system(size: 21, weight: .medium))
      .foregroundStyle(.white).frame(width: size, height: size).cameraGlass()
      .overlay(Circle().strokeBorder(model.isTalking ? HexStyle.amber : .white.opacity(0.35), lineWidth: 1.5))
      .contentShape(Circle())
      .gesture(
        DragGesture(minimumDistance: 0).onChanged { _ in setPressing(true) }
          .onEnded { _ in setPressing(false) }
      )
      .accessibilityLabel(model.isTalking ? "Release to ask" : unavailable ? "Retry voice" : "Hold to ask")
      .accessibilityIdentifier("ask.microphone")
      .accessibilityAddTraits(.isButton)
      .accessibilityAction { setPressing(!isPressing) }
      .accessibilityAction(named: "Microphone settings") { openSettings() }
      .allowsHitTesting((model.cameraReady || needsCameraEntry) && scenePhase == .active)
  }

  private func icon(_ symbol: String, label: String, action: (() -> Void)?) -> some View {
    Button {
      action?()
    } label: {
      RoundIcon(symbol: symbol, size: 19)
    }.accessibilityLabel(label).accessibilityIdentifier("home.\(label.lowercased())").disabled(
      action == nil)
  }

  private func setPressing(_ value: Bool) {
    guard value != isPressing else { return }
    if value && needsCameraEntry && allowed { openCamera(); return }
    if value && (!model.cameraReady || scenePhase != .active) { return }
    isPressing = value
    if value { model.beginTalking() } else { model.endTalking() }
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
  let leave: () -> Void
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
      if capture.isModel {
        CaptureThumbnail(video: capture.directory.appendingPathComponent("still_00000000.jpg"))
          .ignoresSafeArea()
      } else {
        ScanViewer(capture: capture, source: nil, embedded: true)
      }
      VStack {
        HStack {
          Button(action: done) { Image(systemName: "xmark").instrument() }
            .accessibilityLabel("Close").accessibilityIdentifier("upload.done")
          Spacer()
          if capture.isSimulated { Text("Simulated").font(.caption.bold()) }
          if let siteName { Text(siteName).font(.headline).lineLimit(1) }
          Spacer()
          Button { replay = true } label: { Image(systemName: "play.rectangle").instrument() }
            .accessibilityLabel("Replay capture")
        }
        Spacer()
        HStack(spacing: 22) {
          Image(systemName: "checkmark.circle.fill").foregroundStyle(HexStyle.teal)
            .accessibilityLabel("Saved on phone")
          ModelRing(id: capture.id)
          if capture.interrupted {
            Image(systemName: "icloud.slash").accessibilityLabel("Local only")
          } else {
            UploadIndicator(upload: transfer)
              .accessibilityIdentifier(transfer.phase == .stored ? "upload.complete" : "upload.progress")
          }
          if !capture.interrupted, transfer.canRetry, let issue {
            Button {
              if issue == "Sign in" { onSettings?() }
              else if issue == "Location needed" { onSite() }
              else { Task { await upload(manual: true) } }
            } label: {
              Image(systemName: issue == "Sign in" ? "key" :
                (issue == "Location needed" ? "location.slash" : "arrow.clockwise")).instrument()
            }.accessibilityLabel(issue)
          }
          if capture.canTrainSplat {
            Button(action: train) { Image(systemName: "sparkles").instrument().foregroundStyle(HexStyle.amber) }
              .accessibilityLabel("Train on phone").accessibilityIdentifier(TrainingID.start)
          }
          if ModelQueue.shared.jobs[capture.id]?.phase == .ready {
            ShareLink(item: ScanSidecars(capture: capture.directory).model) {
              Image(systemName: "square.and.arrow.up").instrument()
            }.accessibilityLabel("Share model")
          }
        }.font(.title3).padding(14).background(.regularMaterial, in: Capsule())
      }.padding(20)
    }
    .buttonStyle(.plain)
    .task(id: scenePhase) {
      // Background PUT notifications can be coalesced. Reconcile the durable
      // state while the post-scan sheet is visible, including after a wake.
      if LaunchMode.current.isUITest { return }
      if capture.interrupted { return }
      guard scenePhase == .active else { return }
      while !Task.isCancelled && state?.uploadComplete != true {
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
        await queue.refresh(capture, reconcile: true)
      }
    }
    .task(id: PostScanExit.leaves(transfer.phase, replaying: replay)) {
      guard !LaunchMode.current.isUITest, PostScanExit.leaves(transfer.phase, replaying: replay) else { return }
      do { try await Task.sleep(for: PostScanExit.beat) } catch { return }
      if PostScanExit.leaves(transfer.phase, replaying: replay) { leave() }
    }
    .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await upload() } } }
    .onChange(of: siteID) { _, _ in Task { await upload() } }
    .sheet(isPresented: $replay) { CaptureReplay(directory: capture.directory) }
  }
  private func upload(manual: Bool = false) async {
    await queue.enqueue(capture, siteName: siteName, siteID: siteID, manual: manual)
  }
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

@MainActor struct CameraSitePicker: View {
  let siteID: UUID?
  let choose: (UUID?, String?) -> Void
  var requireSite = false
  @Environment(\.dismiss) private var dismiss
  @State private var sites: [GlobeSite] = []
  @State private var loading = true
  @State private var failed = false
  @State private var location = CLLocationManager()
  @State private var camera: MapCameraPosition = .automatic
  @State private var fix: CLLocation?
  @State private var selected: GlobeSite?
  @State private var coordinate: CLLocationCoordinate2D?
  @State private var retry = 0

  var body: some View {
    ZStack(alignment: .bottom) {
      Map(position: $camera) {
        if let fix {
          MapCircle(center: fix.coordinate, radius: max(0, fix.horizontalAccuracy))
            .foregroundStyle(HexStyle.teal.opacity(0.2))
          Marker("", systemImage: "location.fill", coordinate: fix.coordinate).tint(HexStyle.teal)
        }
        if let selected, let coordinate { Marker(selected.name, coordinate: coordinate).tint(HexStyle.amber) }
      }.mapStyle(.hybrid).ignoresSafeArea()
      VStack {
        HStack {
          Button { dismiss() } label: { Image(systemName: "xmark").instrument() }.accessibilityLabel("Close sites")
          Spacer()
          if loading { ProgressView() }
          if failed {
            Button { retry += 1 } label: { Image(systemName: "arrow.clockwise").instrument() }
              .accessibilityLabel("Retry sites")
          }
          Button {
            if location.authorizationStatus == .denied {
              if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
            } else {
              selected = nil
              coordinate = nil
              camera = .userLocation(fallback: .automatic)
            }
          } label: { Image(systemName: "location").instrument() }.accessibilityLabel("Use GPS")
        }
        Spacer()
        ScrollView(.horizontal, showsIndicators: false) {
          HStack {
            ForEach(sites) { site in
              Button(site.name) { selected = site }
                .padding(.horizontal, 16).frame(height: 48)
                .background(.regularMaterial, in: Capsule())
                .foregroundStyle(site.id == selected?.id ? HexStyle.amber : .white)
            }
          }
        }
        Button {
          choose(selected?.id, selected?.name)
          dismiss()
        } label: {
          Image(systemName: "checkmark").instrument().foregroundStyle(HexStyle.amber)
        }.disabled(requireSite && selected == nil).accessibilityLabel("Select site")
      }.padding(18)
    }.presentationDetents([.medium, .large])
    .task {
      guard !LaunchMode.current.isUITest else { return }
      if location.authorizationStatus == .notDetermined { location.requestWhenInUseAuthorization() }
      defer { location.stopUpdatingLocation() }
      while !Task.isCancelled {
        if [.authorizedWhenInUse, .authorizedAlways].contains(location.authorizationStatus) {
          location.startUpdatingLocation()
          fix = location.location
        }
        do { try await Task.sleep(for: .seconds(1)) } catch { return }
      }
    }
    .task(id: retry) {
      loading = true
      failed = false
      defer { loading = false }
      do {
        sites = try await source().sites()
        selected = sites.first { $0.id == siteID }
      } catch { failed = true }
    }
    .task(id: selected?.id) {
      coordinate = nil
      guard let selected else { return }
      do {
        let snapshot = try await source().snapshot(siteID: selected.id)
        try Task.checkCancellation()
        if let ring = snapshot.property.boundary.polygons.first?.first {
          let points = ring.compactMap { $0.count >= 2 ? CLLocationCoordinate2D(latitude: $0[1], longitude: $0[0]) : nil }
          if let point = points.first {
            coordinate = point
            camera = .region(MKCoordinateRegion(center: point, latitudinalMeters: 600, longitudinalMeters: 600))
          }
        }
      } catch { if !Task.isCancelled { failed = true } }
    }
  }

  private func source() throws -> any GlobeDataSource {
    if LaunchMode.current.isUITest { return FakeGlobeDataSource() }
    guard let root = ServiceConfiguration(defaults: .standard).apiRoot else { throw URLError(.badURL) }
    return APIGlobeDataSource(baseURL: root)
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
