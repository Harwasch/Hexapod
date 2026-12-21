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
          if granted && needsCameraEntry { openCamera() }
        }
      } else { openSettings() }
      return
    }
    if needsCameraEntry { openCamera(); return }
    if model.failed && !model.cameraReady && !usesArea { cameraAttempt += 1; return }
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
      if model.recording && model.modelMode {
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
      CameraTimeline { date in
        GeometryReader { geometry in
          VStack {
            header(at: date)
            #if canImport(LiveKit)
              if model.recording, let data = PlacePrompt.shared.thumbnail,
                let image = UIImage(data: data)
              {
                HStack(spacing: 12) {
                  Button { PlacePrompt.shared.choose(true) } label: {
                    Image(uiImage: image).resizable().scaledToFill().frame(width: 116, height: 70)
                      .clipShape(RoundedRectangle(cornerRadius: 12))
                  }.accessibilityLabel("Use this place")
                  Button("New") { PlacePrompt.shared.choose(false) }
                    .font(.headline).frame(width: 80, height: 70)
                }.padding(8).background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 18))
              }
            #endif
            if model.recording, !model.modelMode, let tip = model.scanGuidance.tip {
              Image(systemName: tip.symbol).accessibilityLabel(tip.rawValue)
                .font(.title3).shadow(radius: 3).accessibilityIdentifier("scan.tip")
            }
            if !model.answerEntities.isEmpty {
              HStack {
                Spacer()
                Button("Clear all", systemImage: "xmark") { model.clearAnswer() }.labelStyle(.iconOnly)
                  .font(.caption.weight(.medium)).padding(10)
                  .background(.ultraThinMaterial, in: Capsule())
                  .accessibilityIdentifier("answer.clearAll")
              }
            }
            Spacer()
            if model.simulated || LaunchMode.current.isUITest {
              Text("Simulated").font(.caption).padding(8).background(.black, in: Capsule())
            }
            if building, let id = ModelQueue.shared.active {
              ModelRing(id: id).padding(8).background(.regularMaterial, in: Circle())
            } else if model.capturePhase.archiveFailed {
              Button { onCaptures?() } label: {
                Image(systemName: "doc.badge.ellipsis").instrument().foregroundStyle(.red)
              }.accessibilityLabel("Scan failed")
            } else if !allowed || (model.failed && !model.cameraReady) {
              Button(action: record) {
                Image(systemName: permission == .denied ? "camera.fill" : "camera").instrument()
                  .foregroundStyle(permission == .denied ? Color.red : HexStyle.amber)
              }.accessibilityLabel(allowed ? "Camera unavailable" : "Allow camera")
            } else if model.failed && !model.capturePhase.isBusy {
              Button { if model.failureText == "Voice unavailable" { openSettings() } else { onCaptures?() } } label: {
                Image(systemName: model.failureText == "Voice unavailable" ? "mic.slash" : "exclamationmark.triangle")
                  .instrument().foregroundStyle(HexStyle.amber)
              }.accessibilityLabel(model.failureText)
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
              .pickerStyle(.segmented).labelsHidden().frame(width: 140, height: 44)
              .sensoryFeedback(.selection, trigger: model.modelMode)
              .background(.ultraThinMaterial, in: Capsule()).accessibilityIdentifier("scan.mode")
            }
            if model.card == nil {
              controls.padding(.horizontal, 10).padding(.vertical, 9)
                .background(.ultraThinMaterial, in: Capsule())
                .overlay(Capsule().stroke(.white.opacity(0.16), lineWidth: 0.8))
            }
          }
          .padding(.horizontal, 20).padding(.top, 8).padding(.bottom, 18)
          .animation(
            LaunchMode.current.isUITest || reduced ? Animation?.none : Animation.easeInOut(duration: 0.25),
            value: model.scanGuidance.tip)

        }
      }
      .opacity(trainCapture == nil && !busyArea ? 1 : 0)
      .allowsHitTesting(trainCapture == nil && !busyArea && model.savedCapture == nil)
      .accessibilityHidden(busyArea || model.savedCapture != nil || trainCapture != nil)
      if let area, let session = area.session {
        AreaSurface(owner: area, session: session)
      } else if area?.saving == true {
        CameraStyle.background.ignoresSafeArea().overlay { ProgressView() }
      }
      if let directory = model.savedCapture, trainCapture == nil {
        let capture = LocalCapture(directory: directory, upload: nil)
        if capture.canTrainSplat {
          ScanQualitySheet(capture: capture, siteName: model.siteName, siteID: model.siteID,
            onSettings: onSettings, onSite: { showSites = true }) { build in
            model.observing = model.usesLiveCapture
            model.dismissCapture()
            if build.quality == .fast { trainCapture = capture }
          }.id(directory)
        } else {
          CaptureUploadScreen(
            capture: capture,
            siteName: model.siteName, siteID: model.siteID, duration: model.captureDuration,
            train: { trainCapture = capture },
            onSettings: onSettings, onSite: { showSites = true }, done: model.dismissCapture)
        }
      }
    }
    .overlay {
      if let trainCapture {
        TrainingScreen(capture: trainCapture, registry: registry, camera: model, quickBuild: model.savedCapture == nil) {
          self.trainCapture = nil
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
    .sheet(isPresented: $showSites) { CameraSitePicker(siteID: model.siteID) { model.chooseSite(id: $0, name: $1) } }
    .task(id: model.latestCapture) {
      if let directory = model.latestCapture {
        latestThumbnail = await CapturePreview.image(directory: directory)
      }
    }
    .onAppear {
      visible = true
      permission = AVCaptureDevice.authorizationStatus(for: .video)
    }
    .onChange(of: scenePhase) { _, phase in
      if phase == .active { permission = AVCaptureDevice.authorizationStatus(for: .video) }
      if phase == .background {
        setPressing(false)
        if !model.usesLiveCapture || !model.capturePhase.preservesSession { model.suspend() }
      }
    }
    .onDisappear {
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

  private func header(at date: Date) -> some View {
    HStack {
      icon("globe.americas", label: "Globe", action: onGlobe)
        .opacity(model.capturePhase.isBusy ? 0 : 1).disabled(model.capturePhase.isBusy)
      Spacer()
      Button {
        if !model.capturePhase.isBusy { showSites = true }
      } label: {
        HStack(spacing: 8) {
          if model.capturePhase.isPaused {
            Image(systemName: "pause.fill").foregroundStyle(HexStyle.amber)
            Text("Paused")
          } else if model.recording {
            Circle().fill(CameraStyle.red).frame(width: 9, height: 9)
            Text(CapturePhase.time(model.capturePhase.elapsed(at: date))).monospacedDigit()
          } else if model.observing {
            Image(systemName: "eye").foregroundStyle(CameraStyle.teal)
            Text("Observe")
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
        model.capturePhase.isPaused ? "Scan paused" : model.recording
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
        Button(action: record) {
          ZStack {
            if model.recording && model.modelMode {
              Circle().stroke(.white.opacity(0.2), lineWidth: 4)
              Circle().trim(from: 0, to: CGFloat(model.surfaceCredit))
                .stroke(CameraStyle.teal, style: StrokeStyle(lineWidth: 4, lineCap: .round))
                .rotationEffect(.degrees(-90))
            } else {
              ScanCoverageRing(
                sectors: model.recording ? model.scanGuidance.completedSectors : 0,
                recording: model.recording)
            }
            if model.recording {
              RoundedRectangle(cornerRadius: 8).fill(flash ? HexStyle.teal : HexStyle.amber).frame(width: 32, height: 32)
            } else if model.capturePhase.isBusy {
              CameraActivityIndicator(tint: CameraStyle.red)
            } else {
              Circle().fill(HexStyle.amber).frame(width: 62, height: 62)
              Image(systemName: building || needsCameraEntry ? "camera" : (model.modelMode ? engine.symbol : "circle.hexagongrid.fill"))
                .font(.system(size: 25, weight: .semibold)).foregroundStyle(HexStyle.background)
            }
          }.frame(width: 84, height: 84)
        }
        .accessibilityLabel(building ? "Pause model and open camera" : needsCameraEntry ? "Open camera" : model.recording ? "Stop scan" : "Start scan")
        .accessibilityValue(
          model.recording
            ? model.modelMode ? "\(model.stillCount) stills" : "Viewpoints \(Int(model.scanGuidance.fraction * 100)) percent, \(model.scanGuidance.tip?.rawValue ?? "Scanning")"
            : ""
        )
        .accessibilityIdentifier(model.recording ? "scan.stop" : "home.record")
        .disabled(
          !building && allowed && !needsCameraEntry && !model.recording && (model.capturePhase.isBusy || !model.canRecord ||
            (!usesArea && !model.cameraReady) || (model.modelMode && !ModelCapabilities.available(engine)))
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
            .disabled(model.capturePhase.isPaused)
            .symbolEffect(.bounce, value: model.stillCount)
            .position(x: geometry.size.width - 36, y: 42)
        }
        // Keep the same gesture host alive when Listening moves the microphone.
        microphone(size: 56).scaleEffect(model.isTalking ? 80.0 / 56 : 1)
          .opacity(model.capturePhase.isBusy ? 0 : 1)
          .allowsHitTesting(!model.capturePhase.isBusy)
          .position(x: geometry.size.width - 36, y: 42)

      }
    }.frame(height: 84).buttonStyle(.plain)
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
    Image(systemName: "mic.fill").font(.system(size: size == 80 ? 30 : 24))
      .foregroundStyle(CameraStyle.background).frame(width: size, height: size)
      .background(CameraStyle.text, in: Circle())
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
              else { Task { await upload() } }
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
