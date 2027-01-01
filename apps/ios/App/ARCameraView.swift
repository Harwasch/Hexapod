#if canImport(ARKit) && canImport(RealityKit) && canImport(UIKit)
  @preconcurrency import ARKit
  import AVFoundation
  import Darwin
  import RealityKit
  import Perception
  import LiveSplat
  import SwiftUI
  import UIKit

  @MainActor struct ARCameraView: UIViewRepresentable {
    var isActive: Bool
    var model: CameraModel

    static var supportsDevice: Bool {
      #if targetEnvironment(simulator)
      return false
      #else
      guard #available(iOS 26.0, *), ARWorldTrackingConfiguration.isSupported else { return false }
      return true
      #endif
    }
    static var supportsTriangles: Bool {
      guard supportsDevice,
        ARWorldTrackingConfiguration.supportsSceneReconstruction(.meshWithClassification)
      else { return false }
      return ARWorldTrackingConfiguration.recommendedVideoFormatForHighResolutionFrameCapturing != nil
    }

    func makeUIView(context: Context) -> ARView {
      let view = ARView(
        frame: .zero, cameraMode: model.usesLiveCapture ? .ar : .nonAR,
        automaticallyConfigureSession: false)
      ModelQueue.shared.trackCamera(view)
      ModelQueue.shared.trackCamera(view.session)
      view.debugOptions = []
      let coordinator = context.coordinator
      coordinator.view = view
      view.session.delegate = model.frameFeed
      view.session.delegateQueue = model.frameFeed.queue
      view.addGestureRecognizer(
        UITapGestureRecognizer(target: coordinator, action: #selector(Coordinator.tap(_:))))
      return view
    }

    func updateUIView(_ view: ARView, context: Context) {
      let coordinator = context.coordinator
      if !model.usesLiveCapture {
        if isActive {
          if !coordinator.running {
            model.attach(view)
            model.beginReplay()
            coordinator.running = true
          }
        } else {
          coordinator.stop()
        }
        return
      }
      coordinator.active = isActive && Self.supportsDevice && model.keepsCameraSession
      guard coordinator.active else {
        coordinator.stop()
        if isActive && model.keepsCameraSession { model.reportUnavailable() }
        return
      }
      coordinator.startIfNeeded()
    }

    func makeCoordinator() -> Coordinator { Coordinator(model: model) }
    static func dismantleUIView(_ view: ARView, coordinator: Coordinator) {
      coordinator.active = false
      coordinator.model.invalidateSplatOrigin()
      coordinator.stop()
      view.session.delegate = nil
      view.renderCallbacks.postProcess = nil
      coordinator.model.frameFeed.camera.detach()
    }

    @MainActor final class Coordinator: NSObject {
      weak var view: ARView?
      let model: CameraModel
      var active = false
      var running = false
      var interrupted = false
      private var meshRejected = false
      private var startGeneration = UUID()
      var starting: Task<Void, Never>?
      private var summaryTimer: Timer?
      private var displayLink: CADisplayLink?
      init(model: CameraModel) {
        self.model = model
        super.init()
        model.frameFeed.camera.onMeshRejected = { [weak self] in
          Task { @MainActor [weak self] in self?.retryWithoutMesh() }
        }
        model.frameFeed.camera.onFourKRejected = { [weak self] in
          Task { @MainActor [weak self] in self?.restartWithoutFourK() }
        }
        model.frameFeed.onEvent = { [weak self] event in
          // Preserve the serial delegate's interruption/resume ordering.
          DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            switch event {
            case .tracking(let state):
              self.model.tracking(state)
            case .interrupted:
              self.model.invalidateSplatOrigin()
              self.interrupted = true
              if self.model.recording { self.model.setSessionInterrupted(true) }
              else { self.stop() }
            case .resumed:
              self.interrupted = false
              self.model.setSessionInterrupted(false)
              self.startIfNeeded()
            case .failed:
              self.interrupted = false
              if self.model.frameFeed.camera.usesMesh && !self.model.recording {
                self.retryWithoutMesh()
                return
              }
              self.model.invalidateSplatOrigin()
              self.active = false
              self.stop()
              self.model.reportUnavailable()
            }
          }
        }
      }
      func startIfNeeded() {
        guard active, !interrupted, !running, starting == nil, let view else { return }
        let id = UUID()
        startGeneration = id
        starting = Task { @MainActor [weak self] in
          guard let self else { return }
          defer { if self.startGeneration == id { self.starting = nil } }
          let allowed = AVCaptureDevice.authorizationStatus(for: .video) == .authorized
          guard self.startGeneration == id, !Task.isCancelled else { return }
          guard allowed else {
            self.model.reportUnavailable()
            return
          }
          guard self.active, !self.interrupted else { return }
          self.model.meshUnavailable = self.meshRejected
          let configuration = self.configuration(fourK: true)
          self.model.attach(view)
          view.session.run(configuration, options: [.resetSceneReconstruction])
          self.running = true
          let displayLink = CADisplayLink(target: self, selector: #selector(self.displayFrame))
          displayLink.preferredFrameRateRange = CAFrameRateRange(
            minimum: Float(PerceptionLimits.displayFramesPerSecond),
            maximum: Float(PerceptionLimits.displayFramesPerSecond),
            preferred: Float(PerceptionLimits.displayFramesPerSecond))
          displayLink.add(to: .main, forMode: .common)
          self.displayLink = displayLink
          self.summaryTimer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) {
            [weak self] _ in
            Task { @MainActor [weak self] in self?.model.tick() }
          }
        }
      }
      /// The scan session: gravity-aligned world tracking with raw and smoothed LiDAR depth.
      /// The current scan mode's reconstruction and format are set here, when the camera
      /// opens, so Record never re-runs the session under a starting writer.
      private func configuration(fourK: Bool) -> ARWorldTrackingConfiguration {
        model.scanConfiguration(fourK: fourK, meshRejected: meshRejected)
      }
      private func retryWithoutMesh() {
        guard running, !meshRejected, !model.recording, let view else { return }
        meshRejected = true
        model.meshUnavailable = true
        model.invalidateSplatOrigin()
        view.session.run(configuration(fourK: true), options: [.resetTracking])
      }
      /// The first frames showed 4K without matching depth: run the default format instead.
      func restartWithoutFourK() {
        // A queued home-format rejection may arrive after Model switched streams.
        guard running, !model.recording, !model.frameFeed.camera.usesMesh, let view else { return }
        model.invalidateSplatOrigin()
        view.session.run(configuration(fourK: false), options: [.resetTracking])
      }
      @objc private func displayFrame() { model.displayTick() }
      @objc func tap(_ gesture: UITapGestureRecognizer) {
        guard let view else { return }
        model.tap(gesture.location(in: view))
      }
      func stop() {
        displayLink?.invalidate()
        displayLink = nil
        summaryTimer?.invalidate()
        summaryTimer = nil
        startGeneration = UUID()
        starting?.cancel()
        starting = nil
        if running { model.suspend() }
        view?.session.pause()
        running = false
      }
    }
  }

  extension CameraModel {
    var meshAllowed: Bool {
      ARCameraView.supportsDevice
        && ARWorldTrackingConfiguration.supportsSceneReconstruction(.meshWithClassification)
    }

    /// Build and register the session for the current mode (ScanCameraPlan).
    func scanConfiguration(fourK: Bool, meshRejected: Bool) -> ARWorldTrackingConfiguration {
      let configuration = ARWorldTrackingConfiguration()
      if ARWorldTrackingConfiguration.supportsFrameSemantics([.sceneDepth, .smoothedSceneDepth]) {
        configuration.frameSemantics = [.sceneDepth, .smoothedSceneDepth]
      } else if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) {
        configuration.frameSemantics = [.sceneDepth]
      }
      configuration.worldAlignment = .gravity
      let (fourKFormat, fourKKind) = CaptureCamera.videoFormat()
      let plan = ScanCameraPlan.make(model: modelMode, meshAllowed: meshAllowed && !meshRejected,
        fourK: fourK && fourKFormat != nil)
      var kind = "default"
      switch plan.format {
      case .still:
        if let still = ARWorldTrackingConfiguration.recommendedVideoFormatForHighResolutionFrameCapturing {
          configuration.videoFormat = still
        }
      case .fourK:
        if let fourKFormat { configuration.videoFormat = fourKFormat }
        kind = fourKKind
      case .standard: break
      }
      configuration.sceneReconstruction = plan.mesh ? .meshWithClassification : []
      frameFeed.camera.configure(configuration, kind: kind)
      runningPlan = plan
      return configuration
    }

    /// Mode switches on the home screen re-run the camera once, before any Record,
    /// and drop geometry gathered in the other mode.
    func applyScanMode(in view: ARView) {
      guard !recording, !capturePhase.isBusy, ARCameraView.supportsDevice,
        view.session.configuration != nil else { return }
      let configuration = scanConfiguration(fourK: true, meshRejected: meshUnavailable)
      view.session.run(configuration, options: [.resetSceneReconstruction])
    }

    /// After a scan is saved, drop its geometry with the same configuration, so the
    /// next Record starts clean without a format change or a re-run at start.
    func resetGeometry(in view: ARView) {
      guard !recording, frameFeed.camera.usesMesh,
        let configuration = view.session.configuration as? ARWorldTrackingConfiguration else { return }
      view.session.run(configuration, options: [.resetSceneReconstruction])
    }

    /// Record keeps the session the mode already opened. It re-runs only when that
    /// session could not take the plan (the writer does not exist yet and readiness
    /// waits for the new stream); stopping never re-runs.
    func setReconstruction(_ active: Bool, in view: ARView) {
      guard active, !meshUnavailable, meshAllowed,
        view.session.configuration is ARWorldTrackingConfiguration else { return }
      let wanted = ScanCameraPlan.make(model: modelMode, meshAllowed: true,
        fourK: runningPlan?.format == .fourK)
      guard ScanCameraPlan.rerunAtStart(running: runningPlan, wanted: wanted) else { return }
      let configuration = scanConfiguration(fourK: wanted.format == .fourK, meshRejected: false)
      view.session.run(configuration, options: [.resetSceneReconstruction])
    }
  }

  /// Serial delegate ingress. The room may borrow a frame only during offer().
  final class CameraFrameFeed: NSObject, ARSessionDelegate, @unchecked Sendable {
    enum Event: Sendable {
      case interrupted, resumed, failed
      case tracking(ARSessionLineage.Tracking)
    }
    let queue = DispatchQueue(label: "hex.scan.admission", qos: .userInitiated)
    private let ingress: ScanIngress
    private let lock = NSLock()
    private var mesh: MeshScan?
    func setMesh(_ value: MeshScan?) { lock.withLock { mesh = value } }
    private var preview: ScanPreviewProcessor?
    private var trainedPreview: SavedSplatRenderer?
    private var perceptionDriver: CameraPerceptionDriver?
    private var trainingBusy = false
    private var eventHandler: (@Sendable (Event) -> Void)?
    var onEvent: (@Sendable (Event) -> Void)? {
      get { lock.withLock { eventHandler } }
      set { lock.withLock { eventHandler = newValue } }
    }
    init(ingress: ScanIngress) { self.ingress = ingress }
    func setPreview(_ processor: ScanPreviewProcessor?) {
      lock.withLock {
        preview = processor
      }
    }
    func setTrainedPreview(_ processor: SavedSplatRenderer?) {
      let previous = lock.withLock {
        let previous = trainedPreview
        trainedPreview = processor
        return previous
      }
      if previous !== processor {
        previous?.setLiveCamera(false)
        processor?.setLiveCamera(true)
      }
    }
    func setPerceptionDriver(_ driver: CameraPerceptionDriver?) {
      lock.withLock { perceptionDriver = driver }
    }
    func setTrainingBusy(_ busy: Bool) {
      lock.withLock { trainingBusy = busy }
    }
    var camera: CaptureCamera { ingress.camera }
    // Only accessed on the serial delegate queue.
    private var interrupted = false
    func session(_ session: ARSession, didUpdate frame: ARFrame) {
      guard !interrupted else { return }
      guard !lock.withLock({ trainingBusy }) else {
        // The bounded observe mailbox remains live during local training.
        ingress.offer(frame)
        return
      }
      ingress.camera.observe(frame)
      ingress.offer(frame)
      let consumers = lock.withLock { (preview, perceptionDriver, trainedPreview, mesh) }
      consumers.0?.offer(frame)
      consumers.1?.offer(frame)
      consumers.2?.offer(frame)
      consumers.3?.offer(frame)
    }
    func session(_ session: ARSession, cameraDidChangeTrackingState camera: ARCamera) {
      let state: ARSessionLineage.Tracking
      switch camera.trackingState {
      case .normal: state = .normal
      case .notAvailable: state = .unavailable
      case .limited(.relocalizing): state = .relocalizing
      case .limited: state = .limited
      @unknown default: state = .unavailable
      }
      onEvent?(.tracking(state))
    }
    func sessionWasInterrupted(_ session: ARSession) {
      interrupted = true
      ingress.noteInterruption(true)
      onEvent?(.interrupted)
    }
    func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool {
      ingress.readyForStill
    }
    func sessionInterruptionEnded(_ session: ARSession) {
      // ARKit resumes automatically. Don't reset tracking or re-run the format probe.
      interrupted = false
      ingress.noteInterruption(false)
      onEvent?(.resumed)
    }
    func session(_ session: ARSession, didFailWithError error: Error) {
      interrupted = false
      if ingress.hasWriter { ModelDiagnostics.failure(error, stage: "session") }
      ingress.stop(error: ModelDiagnostics.reason(error))
      onEvent?(.failed)
    }
  }
#endif
