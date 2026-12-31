import ARAnswer
import ARKit
import Capture
import EntitySchema
import Foundation
import LiveSplat
import Observation
import Perception
import RealityKit
import Router
import UIKit
import Voice
import simd

@MainActor protocol RecordingControl: AnyObject {
  var isRecording: Bool { get }
  func toggleRecording()
}

@MainActor protocol PushToTalkControl: AnyObject {
  func beginTalking()
  func endTalking()
}

/// The camera shares providers and one world coordinate frame.
@MainActor @Observable final class CameraModel: PushToTalkControl {
  private(set) var cameraReady = false
  private(set) var isTalking = false
  private(set) var recording = false
  /// The slow-down cue while recording: predicted motion blur (CaptureCamera, MotionBlurMeter).
  private(set) var motionLevel = MotionBlurMeter.Level.steady
  private(set) var failed = false
  private(set) var failureText = "Unavailable"
  private(set) var capturePhase = CapturePhase.idle
  private(set) var preparingVoice = false
  private(set) var transcript = ""
  private(set) var question = ""
  private(set) var answerText = ""
  private(set) var answering = false
  var latestCapture: URL?
  var savedCapture: URL?
  var captureDuration: TimeInterval = 0
  var siteName: String?
  var placeName: String?
  var siteID: UUID?
  private var recordingStarted: Date?
  var modelMode = false {
    // Open the camera for the new mode now, so Record never re-runs it.
    didSet { if modelMode != oldValue, let view = arView { applyScanMode(in: view) } }
  }
  @ObservationIgnored var runningPlan: ScanCameraPlan?
  var requestedPlace: String?
  var scanRequested = false

  // MARK: Place before Scan, and the AR world it starts in

  /// Set by the before-scan picker. A named target (Scan here, Resume) needs no pick.
  private(set) var placePicked = false
  var needsPlacePick: Bool { recorder.targetScene == nil && !placePicked && !recording }
  /// Keeps the AR camera mounted after Save until the Stop-time world map is read.
  private(set) var holdingCamera = false
  /// The point the camera looked at when Stop was pressed, in the scan's ARKit frame.
  private(set) var viewCentre: [Double]?
  @ObservationIgnored private var lineage = ARSessionLineage(place: nil, loaded: nil)
  /// Set while Record waits (up to 10 s) for ARKit to find the place's saved map.
  private(set) var findingPlace: ClosedRange<Date>?
  @ObservationIgnored private var findingTask: Task<Void, Never>?

  /// One tap in the picker: an existing place (`id`) or a new place (`nil`).
  func pickPlace(_ id: UUID?, name: String?) {
    placePicked = true
    recorder.targetScene = id
    placeName = name
    // Load the place's map now, so ARKit can relocalize before Record.
    prepareWorld(for: id)
  }

  /// Start the session from the place's saved map when there is one (task 6). The scan
  /// only reports what ARKit says; placing it in the place is the server's job.
  private func prepareWorld(for place: UUID?) {
    guard usesLiveCapture, beforeRecord, let view = arView, lineage.place != place || place == nil else { return }
    let saved = place.flatMap { PlaceMapStore.shared.load($0) }
    guard let place, let saved,
      let map = try? NSKeyedUnarchiver.unarchivedObject(ofClass: ARWorldMap.self, from: saved.map)
    else {
      // Another place's map must not stay under this one.
      if lineage.loaded != nil, beforeRecord { dropMap() }
      lineage = ARSessionLineage(place: place, loaded: nil, newID: lineage.sessionID,
        trackingResets: lineage.trackingResets)
      return
    }
    let configuration = scanConfiguration(fourK: runningPlan?.format == .fourK, meshRejected: meshUnavailable)
    configuration.initialWorldMap = map
    view.session.run(configuration, options: [.resetTracking, .removeExistingAnchors])
    let loaded = ARSessionLineage(place: place, loaded: saved.meta)
    lineage = loaded
    invalidateSplatOrigin()
    // Until ARKit recognises the area there is no mesh, no keyframes and no admission.
    Task { @MainActor [weak self] in
      try? await Task.sleep(for: .seconds(ARSessionLineage.relocalizeTimeout))
      guard let self, self.lineage.sessionID == loaded.sessionID else { return }
      self.dropMapIfStale()
    }
  }

  /// At Record, before the first frame: a map ARKit has not relocalized into yet is
  /// dropped now, and recording starts on the fresh session. After this, never rerun.
  private func settleWorld(for place: UUID?) {
    guard usesLiveCapture else { return }
    switch lineage.atRecord(for: place) {
    case .keep: break
    case .dropMap:
      dropMap()
      lineage = ARSessionLineage(place: place, loaded: nil, newID: lineage.sessionID,
        trackingResets: lineage.trackingResets)
    case .fresh: lineage = ARSessionLineage(place: place, loaded: nil, newID: lineage.sessionID)
    }
  }

  /// The loaded map had its time and ARKit never relocalized: run the session fresh.
  /// Only before Record: a rerun while recording would move the scan's poses to a new frame.
  private func dropMapIfStale() {
    guard beforeRecord, lineage.abandonsMap(at: Date()) else { return }
    dropMap()
  }

  /// Neither recording nor starting to: the only time the session may be rerun.
  private var beforeRecord: Bool {
    if recording { return false }
    if case .starting = capturePhase { return false }
    return true
  }

  private func dropMap() {
    guard usesLiveCapture, let view = arView else { return }
    let configuration = scanConfiguration(fourK: runningPlan?.format == .fourK, meshRejected: meshUnavailable)
    view.session.run(configuration, options: [.resetTracking, .removeExistingAnchors])
    lineage = lineage.withoutMap()
    invalidateSplatOrigin()
  }

  /// From the AR delegate, on the main actor, in order.
  func tracking(_ state: ARSessionLineage.Tracking) {
    let joined = lineage.observe(state, at: Date())
    if findingPlace != nil {
      // Found: Record starts on the map.
      if joined { finishFinding() }
      return
    }
    dropMapIfStale()
    guard joined, recording, let directory = recorder.recordingDirectory,
      let scan = UUID(uuidString: directory.lastPathComponent) else { return }
    let pose = arView?.session.currentFrame.map { frame -> [Float] in
      let c = frame.camera.transform.columns
      return [c.0, c.1, c.2, c.3].flatMap { [$0.x, $0.y, $0.z, $0.w] }
    }
    SceneHTTP.relocalized(scanID: scan, session: lineage.start, pose: pose, directory: directory)
  }

  /// On Stop, before the camera goes: keep this session's map for the place when the
  /// session started fresh or rejoined the saved map; a session that never relocalized
  /// into a loaded map is in another frame, so the old map stays.
  private func captureWorldMap() {
    viewCentre = nil
    guard usesLiveCapture, let view = arView, let directory = recorder.recordingDirectory,
      let scan = UUID(uuidString: directory.lastPathComponent) else { return }
    if let frame = view.session.currentFrame {
      let t = frame.camera.transform
      let depth = Float(CaptureCamera.centreDepth(frame) ?? 1.5)
      let forward = -SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z)
      let centre = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z) + forward * depth
      viewCentre = [Double(centre.x), Double(centre.y), Double(centre.z)]
    }
    guard lineage.savesMap else { return }
    let session = lineage.sessionID, place = lineage.place
    holdingCamera = true
    Task { @MainActor [weak self] in
      try? await Task.sleep(for: .seconds(5))
      self?.holdingCamera = false
    }
    // @Sendable: ARKit calls back on its own queue, never the main actor.
    view.session.getCurrentWorldMap { @Sendable [weak self] map, _ in
      let data = map.flatMap { try? NSKeyedArchiver.archivedData(withRootObject: $0, requiringSecureCoding: true) }
      Task { @MainActor [weak self] in self?.holdingCamera = false }
      guard let data else { return }
      Task.detached(priority: .utility) {
        // A new place has its id once admission answers; wait for it briefly.
        var target = place
        for _ in 0..<20 where target == nil {
          target = ScanVisit.read(directory)?.sceneID
          if target == nil { try? await Task.sleep(for: .seconds(3)) }
        }
        guard let target else { return }
        do {
          try PlaceMapStore.shared.save(data, meta: PlaceMapMeta(arSessionId: session, scanId: scan,
            savedAt: Date()), place: target)
        } catch {
          SessionJournal.note(.error(stage: "worldMap", code: ModelDiagnostics.reason(error)), in: directory)
        }
      }
    }
  }
  func resumeScan(scene: UUID?) {
    recorder.targetScene = scene
    dismissCapture()
    scanRequested = !cameraReady
    if cameraReady { toggleRecording() }
  }

  /// `start: false` opens the camera ready to record (Places' New place) instead of recording.
  func requestScan(_ row: ScanTarget?, start: Bool = true) {
    placeName = row?.name
    if let row {
      siteName = row.details?.siteName
      siteID = row.details?.siteID
      // Area owns a different camera and cannot publish to an existing room.
      modelMode = usesLiveCapture && row.model
        && (row.sceneID == nil || ModelEngine.selected() != .area)
    }
    recorder.targetScene = row?.sceneID
    scanRequested = start
  }

  // Read the worker's committed RGB frames off the delegate path.
  func followFrameCount() async {
    guard !modelMode, let worker = recorder.worker else { return }
    while recording && !Task.isCancelled {
      let count = await worker.index
      guard !Task.isCancelled, worker === recorder.worker else { return }
      stillCount = count
      do { try await Task.sleep(for: .milliseconds(250)) } catch { return }
    }
  }
  private(set) var stillCount = 0
  private(set) var surfaceCredit = 0.0
  func shutter() { recorder.mesh?.shutter() }
  var splatEnabled: Bool {
    if modelMode { return false }
    return (liveSplat as? DefaultLiveSplatRenderer)?.preference.previewEnabled ?? (liveSplat != nil)
  }
  var answerEntities: [EntitySchema.Entity] { presentation.entities }
  var answerConnecting: Bool { presentation.isConnecting }

  var card: EntitySchema.Entity?
  private var presentation = AnswerPresentation()
  private let voice: any VoiceInput
  var waveform: [Float] { voice.waveform }
  let perception: ScenePerception
  private let router: any AnswerRouting
  private let recorder = SharedSessionRecorder()
  let frameFeed: CameraFrameFeed
  private var overlay: (any AnswerOverlaySink)?
  private let captureSource: any CameraCaptureSource
  private let fakeOverlay: Bool
  let simulated: Bool
  let liveSplat: (any LiveSplatRenderer)?
  private var replayTask: Task<Void, Never>?
  private var previewTask: Task<Void, Never>?
  var usesLiveCapture: Bool { captureSource.usesLiveSession }
  var canRecord: Bool { usesLiveCapture || (simulated && captureSource.fixtureDirectory != nil) }
  struct ScreenPin: Identifiable {
    let id: Int
    let x: CGFloat
    let y: CGFloat
  }
  private(set) var screenPins: [ScreenPin] = []
  private(set) var previewGeneration = 0
  var previewSize: CGSize = .zero
  private func updatePins() {
    if LaunchMode.current.isUITest && simulated {
      screenPins = presentation.entities.indices.map {
        ScreenPin(id: $0, x: previewSize.width / 2, y: previewSize.height * 0.55)
      }
      return
    }
    guard let view = arView else {
      screenPins = []
      return
    }
    screenPins = presentation.entities.enumerated().compactMap { index, entity in
      let p = entity.anchor.world
      let top = SIMD3(Float(p.x), Float(p.y + entity.extent.y / 2), Float(p.z))
      if let point = view.project(top), view.bounds.contains(point) {
        return ScreenPin(id: index, x: point.x, y: max(22, point.y - 18))
      }
      if simulated {
        return ScreenPin(id: index, x: view.bounds.midX, y: view.bounds.height * 0.55)
      }
      return nil
    }
  }
  func openPin(_ index: Int) {
    guard presentation.entities.indices.contains(index) else { return }
    card = presentation.entities[index]
  }
  private weak var arView: ARView?
  private var splatWorld = SplatWorldOrigin()
  private(set) var trainingBusy = false
  private var trainingNeedsInPlace = false
  var keepsCameraSession: Bool {
    TrainingCameraPolicy.keepSession(trainingBusy: trainingBusy, needsInPlace: trainingNeedsInPlace)
  }
  private var perceptionEnabled: Bool {
    TrainingCameraPolicy.perceptionEnabled(trainingBusy: trainingBusy,
      captureBusy: capturePhase.isBusy, talking: isTalking, answering: answering)
  }
  func setTrainingBusy(_ busy: Bool, capture: URL) {
    if busy && !trainingBusy { trainingNeedsInPlace = canPlaceSplat(capture: capture) }
    trainingBusy = busy
    frameFeed.setTrainingBusy(busy)
    perceptionDriver?.setEnabled(perceptionEnabled)
    if !busy { trainingNeedsInPlace = false }
  }
  func setSessionInterrupted(_ paused: Bool) {
    capturePhase.setInterrupted(paused)
  }
  func invalidateSplatOrigin() {
    splatWorld.invalidate()
    trainingNeedsInPlace = false
  }
  func canPlaceSplat(capture: URL) -> Bool {
    guard !LaunchMode.current.isUITest, usesLiveCapture, cameraReady, let view = arView, view.session.currentFrame != nil else { return false }
    return splatWorld.permits(capture: capture, session: ObjectIdentifier(view.session))
  }
  func trainedSplatCamera(capture: URL) -> (view: simd_float4x4, projection: simd_float4x4, size: CGSize)? {
    guard canPlaceSplat(capture: capture), let view = arView,
      let frame = view.session.currentFrame else { return nil }
    let orientation = view.window?.windowScene?.interfaceOrientation ?? .portrait
    return (frame.camera.viewMatrix(for: orientation),
      frame.camera.projectionMatrix(for: orientation, viewportSize: view.bounds.size, zNear: 0.02, zFar: 100), view.bounds.size)
  }
  func showTrainedSplat(_ renderer: SavedSplatRenderer?) {
    guard let view = arView else { frameFeed.setTrainedPreview(nil); return }
    renderer?.setViewport(view.bounds.size)
    frameFeed.setTrainedPreview(renderer)
    if let renderer {
      view.renderCallbacks.postProcess = { @Sendable context in renderer.composite(context) }
    } else { view.renderCallbacks.postProcess = nil }
  }
  private var voiceTask: Task<Void, Never>?
  private var answerTask: Task<Void, Never>?
  private var questionGeneration = UUID()
  private var voiceGeneration = UUID()
  private var perceptionDriver: CameraPerceptionDriver?
  private var tapSelectionActive = false
  private(set) var perceptionMetrics = InferenceMetrics()
  private var selectionFeedback = CameraSelectionFeedback()
  private(set) var pipelineDiagnostics = "Metal self-check not run"
  var selectionDiagnostics: String {
    "Last refusal: \(selectionFeedback.lastRefusal?.description ?? "none")"
  }
  private func receiveTap(_ result: TapAdmissionResult, log: Bool = true) {
    if log, case .refused(let reason) = result {
      CameraDiagnostics.record("Selection refused: \(reason)")
    }
    let hadBanner = selectionFeedback.banner != nil
    selectionFeedback.receive(result)
    guard !capturePhase.isBusy, !capturePhase.archiveFailed else { return }
    if let banner = selectionFeedback.banner {
      failureText = banner
      failed = true
    } else if hadBanner || failureText == "Selection unavailable" {
      failed = false
    }
  }
  var perceptionPerformance: String {
    if !perceptionEnabled { return "Vision paused" }
    return String(
      format: "Vision %.1f Hz · %.0f ms · target ≥%.0f Hz",
      perceptionMetrics.achievedHz, perceptionMetrics.averageDurationMilliseconds,
      PerceptionLimits.targetInferenceHz)
  }

  init(providers: CameraProviders) {
    voice = providers.voice
    perception = ScenePerception(scene: providers.perception)
    captureSource = providers.capture
    fakeOverlay = providers.fakeOverlay
    simulated = providers.simulated
    liveSplat = providers.liveSplat
    router = AnswerRouter(
      planner: providers.planner, fast: DeviceFastAnswer(scene: perception), deep: providers.deep)
    frameFeed = CameraFrameFeed(ingress: recorder.ingress)
    siteName = UserDefaults.standard.string(forKey: "hex.currentSite.name")
    siteID = UserDefaults.standard.string(forKey: "hex.currentSite.id").flatMap(
      UUID.init(uuidString:))
    recorder.captureDetails = { [weak self] in
      CaptureDetails(
        siteName: self?.siteName, siteID: self?.siteID, duration: self?.captureDuration ?? 0)
    }
    recorder.pauseModelCamera = { [weak self] in self?.arView?.session.pause() }
    recorder.scanSession = { [weak self] in self?.lineage.start }
    recorder.enableMesh = { [weak self] in
      if let self, let view = self.arView { self.setReconstruction(true, in: view) }
    }
    recorder.onPhase = { [weak self] phase in
      guard let self else { return }
      capturePhase = phase
      switch phase {
      case .starting:
        if let view = arView { setReconstruction(true, in: view) }
      case .recording(let start):
        placePicked = false
        perceptionDriver?.setEnabled(false)
        recordingStarted = start
        stillCount = 0
        surfaceCredit = 0
        (overlay as? RealityAnswerOverlay)?.setScanning(true)
        liveSplat?.start()
        showingMesh = false
        installedSplat = false
        if let view = arView, let worker = recorder.worker {
          recorder.mesh = MeshScan(size: view.bounds.size, session: modelMode ? view.session : nil,
            ingress: recorder.ingress, worker: worker)
          if let mesh = recorder.mesh { ModelQueue.shared.trackCamera(mesh) }
          frameFeed.setMesh(recorder.mesh)
        }
        if !modelMode && (splatEnabled || recorder.mesh == nil) { installPreview() }
      case .paused: break
      case .stopping:
        captureWorldMap()
        captureDuration = LaunchMode.current.date().timeIntervalSince(
          recordingStarted ?? LaunchMode.current.date())
        frameFeed.setMesh(nil)
        frameFeed.setPreview(nil)
        liveSplat?.stop()
        arView?.renderCallbacks.postProcess = nil
        (overlay as? RealityAnswerOverlay)?.setScanning(false)
      case .saved(let directory):
        // The camera keeps the mode's session; the next Record reuses it as is.
        // Model pauses the camera for reconstruction and reopens clean.
        if !modelMode, let view = arView { resetGeometry(in: view) }
        if !forDrone { savedCapture = directory }
        if usesLiveCapture, cameraReady, let view = arView {
          splatWorld.record(capture: directory, session: ObjectIdentifier(view.session))
        } else { splatWorld.invalidate() }
        latestCapture = directory
        published(directory)
      case .idle, .failed:
        ModelQueue.shared.environment(camera: forDrone)
        guard case .failed = phase else { return }
        failureText = "Scan failed"
        frameFeed.setMesh(nil)
        frameFeed.setPreview(nil)
        liveSplat?.stop()
        arView?.renderCallbacks.postProcess = nil
        (overlay as? RealityAnswerOverlay)?.setScanning(false)
      }
    }
    recorder.onChange = { [weak self] active, failure in
      self?.recording = active
      if failure {
        self?.failed = true
        self?.failureText = "Camera unavailable"
      }
    }
  }

  // MARK: Drone

  /// From the spin until the drone's screen closes. The scan is saved and uploaded like any other,
  /// but the camera stays on: the drone is placed in this same world. No model is built meanwhile.
  private(set) var forDrone = false
  var arSession: ARSession? { arView?.session }
  @ObservationIgnored private var droneSpin: URL?
  @ObservationIgnored private var dronePlace: UUID?
  var holdsDroneWorld: Bool { droneSpin.map { canPlaceSplat(capture: $0) } ?? false }

  func startDroneSpin() async throws {
    guard usesLiveCapture, cameraReady, !recording, !capturePhase.isBusy else {
      throw CaptureError.recordingFailed
    }
    // A recorder uses a place once. A second try belongs to the same one.
    if forDrone { recorder.targetScene = dronePlace } else { dronePlace = recorder.targetScene }
    forDrone = true
    droneSpin = nil
    modelMode = false
    toggleRecording()
    do {
      while !recording {
        guard findingPlace != nil || capturePhase.isBusy else { throw CaptureError.recordingFailed }
        try await Task.sleep(for: .milliseconds(50))
      }
    } catch {
      endFinding()
      recorder.stop()
      throw error
    }
  }

  func finishDroneSpin() async throws -> URL {
    guard recording else { throw CaptureError.recordingFailed }
    recorder.stop()
    while capturePhase.isBusy { try await Task.sleep(for: .milliseconds(50)) }
    guard case .saved(let directory) = capturePhase else { throw CaptureError.recordingFailed }
    droneSpin = directory
    guard holdsDroneWorld else { throw CaptureError.incomplete }
    return directory
  }

  /// The drone's screen is gone. The camera screen is ready for the next scan.
  func endDrone() {
    guard forDrone else { return }
    forDrone = false
    droneSpin = nil
    if !recording { ModelQueue.shared.environment(camera: false) }
    if savedCapture == nil, case .saved = capturePhase { dismissCapture() }
  }

  func yieldCamera() {
    arView?.session.pause()
    suspend()
    invalidateSplatOrigin()
  }

  func areaFailed(_ error: any Error) {
    failed = true
    failureText = "Area capture failed"
    ModelDiagnostics.failure(error)
    ModelQueue.shared.environment(camera: false)
  }

  func areaSaved(_ directory: URL, duration: Double, manifest: CaptureManifest?) {
    captureDuration = duration
    capturePhase = .saved(directory)
    savedCapture = directory
    latestCapture = directory
    published(directory, manifest: manifest)
  }

  private func published(_ directory: URL, manifest: CaptureManifest? = nil) {
    let capture = LocalCapture(directory: directory, upload: nil)
    if capture.isModel { arView?.session.pause() }
    if capture.interrupted {
      ModelQueue.shared.enqueueFrozen(capture)
      ModelQueue.shared.environment(camera: forDrone)
      return
    }
    Task { [siteName, siteID] in
      await CaptureUploadQueue.shared.enqueue(capture, siteName: siteName, siteID: siteID)
    }
    Task {
      if capture.isModel {
        let input: CaptureManifest?
        if let manifest { input = manifest }
        else { input = await Task.detached { ModelQueue.manifest(directory) }.value }
        if let input { ModelQueue.shared.enqueue(directory, manifest: input) }
      }
      ModelQueue.shared.environment(camera: forDrone)
    }
  }

  func reportUnavailable() {
    failed = true
    cameraReady = false
  }

  func attach(_ view: ARView) {
    guard !LaunchMode.current.isUITest else { return }
    // A new ARView is a new ARSession with its own world.
    if arView !== view { lineage = ARSessionLineage(place: nil, loaded: nil) }
    arView = view
    cameraReady = true
    overlay?.remove()
    let attachment = CameraAttachment.attach(
      makeOverlay: { () throws -> any AnswerOverlaySink in
        if fakeOverlay { return FakeOverlaySink() }
        return try RealityAnswerOverlay(view: view)
      },
      makeDriver: { overlay -> CameraPerceptionDriver? in
        guard usesLiveCapture else { return nil }
        let renderer = (overlay as? RealityAnswerOverlay)?.worldSurfaceRenderer
        let driver =
          perceptionDriver ?? CameraPerceptionDriver(scene: perception, renderer: renderer)
        driver.setRenderer(renderer)
        driver.setEnabled(perceptionEnabled)
        return driver
      })
    overlay = attachment.overlay
    perceptionDriver = attachment.driver
    if let reality = overlay as? RealityAnswerOverlay {
      pipelineDiagnostics = reality.pipelineChecks.map(\.description).joined(separator: "\n")
    } else if let error = attachment.overlayError {
      pipelineDiagnostics = "Overlay failed: \(error)"
      CameraDiagnostics.record(pipelineDiagnostics)
    } else {
      pipelineDiagnostics = "Metal self-check skipped: simulated overlay"
    }
    frameFeed.setPerceptionDriver(perceptionDriver)
    (overlay as? RealityAnswerOverlay)?.enableWorldHighlight()
    displayTick()
    failed = false
  }

  func beginUITestPreview(size: CGSize) {
    previewSize = size
    guard LaunchMode.current.isUITest, !usesLiveCapture else { return }
    #if DEBUG
      if LaunchMode.current.showBuild, let source = captureSource.fixtureDirectory {
        FixtureCaptureRecording.BoardHistory.shared.prepare(source: source.appendingPathComponent("bundle"),
          root: LaunchMode.current.captureRoot, siteID: siteID)
      }
    #endif
    overlay = FakeOverlaySink()
    beginReplay()
  }

  func beginReplay() {
    guard !usesLiveCapture, replayTask == nil else { return }
    replayTask = Task { [weak self] in
      guard let self else { return }
      do {
        for try await snapshot in captureSource.frames() {
          try Task.checkCancellation()
          let time = ProcessInfo.processInfo.systemUptime
          await perception.update(snapshot, viewportToImage: [1, 0, 0, 1, 0, 0], capturedAt: time)
          cameraReady = true
          let entities = try await perception.inspect(.init(subject: "subject", tools: [.count]))
          overlay?.update(entities: entities)
          highlight(await perception.selection())
          if LaunchMode.current.isUITest { break }
        }
      } catch is CancellationError {} catch { failed = true }
    }
  }

  var meshUnavailable = false
  private var showingMesh = false
  private var installedSplat = false
  private func installPreview() {
    guard let renderer = liveSplat as? DefaultLiveSplatRenderer, let view = arView else { return }
    installedSplat = true
    do {
      let processor = try renderer.preparePreview()
      // Both optional preview styles use the same world-space veil.
      if !splatEnabled { processor.setStyle(splat: false, coverage: true) }
      processor.setActive(true, enabled: true)
      processor.setViewport(
        view.bounds.size, orientation: view.window?.windowScene?.interfaceOrientation ?? .portrait)
      frameFeed.setPreview(processor)
      view.renderCallbacks.postProcess = { @Sendable context in processor.render(context) }
    } catch {
      CameraDiagnostics.record("Preview unavailable")
    }
  }

  /// Called by a 10 Hz UI timer, never from the ARSession delegate.
  func tick() {
    guard !LaunchMode.current.isUITest else { return }
    recorder.pollFailure()
    guard !capturePhase.isPaused else { return }
    let level = recording && usesLiveCapture ? frameFeed.camera.motionLevel : .steady
    if level != motionLevel { motionLevel = level }
    if let driver = perceptionDriver {
      let enabled = perceptionEnabled
      driver.setEnabled(enabled)
      if enabled { (overlay as? RealityAnswerOverlay)?.enableWorldHighlight() }
      perceptionMetrics = driver.metrics
      for event in driver.takeTapEvents() { receiveTap(event, log: false) }
      if let result = driver.takeResult(), driver.isCurrent(result.generation), perceptionEnabled
      {
        if tapSelectionActive {
          presentation.replaceSelection(result.selection.entities)
          overlay?.update(entities: presentation.entities)
          updatePins()
          highlight(result.selection)
        }
        if result.tapped {
          card = result.card
        }
      }
    }
    updatePins()
    if recording {
      if let renderer = liveSplat as? DefaultLiveSplatRenderer, let view = arView {
        let mesh = recorder.mesh
        if modelMode { stillCount = mesh?.stillCount ?? 0 }
        surfaceCredit = mesh?.credit ?? 0
        mesh?.resize(view.bounds.size, orientation: view.window?.windowScene?.interfaceOrientation ?? .portrait)
        let useMesh = !splatEnabled && mesh?.ready == true
        if showingMesh != useMesh || (!useMesh && !installedSplat &&
          (splatEnabled || capturePhase.elapsed(at: Date()) > 2)) {
          showingMesh = useMesh
          if useMesh, let mesh {
            frameFeed.setPreview(nil)
            renderer.processor?.setActive(false, enabled: false)
            view.renderCallbacks.postProcess = { @Sendable context in mesh.render(context) }
          } else if !modelMode {
            installPreview()
          }
        }
        renderer.processor?.setViewport(
          view.bounds.size, orientation: view.window?.windowScene?.interfaceOrientation ?? .portrait
        )
        if !useMesh { renderer.processor?.setCoverage(mesh?.cleared) }
      }
      return
    }
  }

  /// Lightweight camera uniforms only. Surface rasterization happens on the GPU each display frame.
  func displayTick() {
    guard !LaunchMode.current.isUITest, !trainingBusy else { return }
    guard let view = arView, let driver = perceptionDriver else { return }
    driver.setViewport(
      size: view.bounds.size,
      orientation: view.window?.windowScene?.interfaceOrientation ?? .portrait)
    if let frame = view.session.currentFrame { driver.display(frame) }
  }

  func tap(_ point: CGPoint) {
    guard !capturePhase.isBusy, !trainingBusy else {
      receiveTap(.refused(.disabled))
      return
    }
    guard let view = arView else {
      receiveTap(.refused(.noDriver))
      return
    }
    guard view.bounds.width > 0, view.bounds.height > 0 else {
      receiveTap(.refused(.noViewport))
      return
    }
    card = nil
    answerTask?.cancel()
    questionGeneration = UUID()
    question = ""
    answerText = ""
    answering = false
    tapSelectionActive = true
    overlay?.stopSpeaking()
    let router = router
    Task { await router.cancel() }
    if let driver = perceptionDriver {
      driver.setEnabled(perceptionEnabled)
      let outcome = driver.select(
        ImagePoint(
          x: Double(point.x / view.bounds.width),
          y: Double(point.y / view.bounds.height)), frame: view.session.currentFrame)
      receiveTap(outcome)
      return
    }
    if usesLiveCapture {
      receiveTap(.refused(.noDriver))
      return
    }
    // Explicit simulated replay has no ARFrame or live camera projection.
    let generation = questionGeneration
    answerTask = Task {
      do {
        let previousCount = presentation.entities.count
        let selection = try await perception.select(
          ImagePoint(
            x: Double(point.x / view.bounds.width),
            y: Double(point.y / view.bounds.height)))
        guard generation == questionGeneration, !Task.isCancelled else { return }
        presentation.replaceSelection(selection.entities)
        updatePins()
        card = selection.entities.count > previousCount ? selection.entities.last : nil
        highlight(selection)
        receiveTap(.accepted)
      } catch is CancellationError {} catch {
        receiveTap(.refused(.inferenceFailed(String(describing: error))))
      }
    }
  }

  func toggleRecording() {
    guard canRecord, cameraReady else { return }
    if !usesLiveCapture {
      toggleFixtureRecording()
      return
    }
    if case .stopping = capturePhase { return }
    if case .starting = capturePhase { return }
    failed = false
    if !LaunchMode.current.isUITest {
      UIImpactFeedbackGenerator(style: .medium).impactOccurred()
    }
    if !recording {
      clearAnswer()
    }
    ModelQueue.shared.environment(camera: true)
    recorder.model = modelMode
    if !recording {
      // Record, the picker, Scan here and Resume all start here, so all load the place's map.
      let tapped = findingPlace != nil
      endFinding()
      prepareWorld(for: recorder.targetScene)
      if lineage.autoStart(at: Date(), tapped: tapped) == .wait,
        let deadline = lineage.findingDeadline {
        beginFinding(until: deadline)
        return
      }
      settleWorld(for: recorder.targetScene)
    }
    recorder.toggleRecording()
  }

  /// The live camera stays up with Finding place; Record starts when ARKit relocalizes
  /// (tracking), when the deadline passes (without the map), or on a tap (without it).
  private func beginFinding(until deadline: Date) {
    findingPlace = Date()...max(Date(), deadline)
    findingTask = Task { @MainActor [weak self] in
      try? await Task.sleep(for: .seconds(max(0, deadline.timeIntervalSinceNow)))
      guard !Task.isCancelled, let self, self.findingPlace != nil else { return }
      self.finishFinding()
    }
  }

  /// Start now; if the camera can't record, the wait still ends instead of hanging.
  private func finishFinding() {
    toggleRecording()
    if findingPlace != nil { endFinding() }
  }

  private func endFinding() {
    findingTask?.cancel()
    findingTask = nil
    findingPlace = nil
  }

  private func toggleFixtureRecording() {
    guard let source = captureSource.fixtureDirectory else { return }
    if recording {
      recording = false
      capturePhase = .stopping
      captureDuration = LaunchMode.current.date().timeIntervalSince(
        recordingStarted ?? LaunchMode.current.date())
      previewTask?.cancel()
      liveSplat?.stop()
      let destination = LaunchMode.current.captureRoot.appendingPathComponent(UUID().uuidString)
      let details = CaptureDetails(siteName: siteName, siteID: siteID, duration: captureDuration)
      Task {
        do {
          #if DEBUG
            let room = LaunchMode.current.showBuild ? FixtureCaptureRecording.BoardHistory.shared.room : nil
          #else
            let room: UUID? = nil
          #endif
          let directory = try await FixtureCaptureRecording.stop(source: source.appendingPathComponent("bundle"),
            destination: destination, details: details, room: room)
          capturePhase = .saved(directory)
          latestCapture = directory
          savedCapture = directory
          published(directory)
        } catch {
          capturePhase = .failed
          failureText = "Scan failed"
          failed = true
        }
      }
    } else if !capturePhase.isBusy {
      clearAnswer()
      let start = LaunchMode.current.date().addingTimeInterval(-Double(LaunchMode.current.fixtureSeconds))
      recordingStarted = start
      capturePhase = .recording(start)
      recording = true
      placePicked = false
      previewGeneration = 0
      liveSplat?.start()
      if LaunchMode.current.isUITest { seedStaticPreview() }
    }
  }

  private func seedStaticPreview() {
    guard let directory = LaunchMode.current.previewDirectory, let renderer = liveSplat else { return }
    previewTask?.cancel()
    previewTask = Task {
      do {
        try await FixtureSplatPreview.seed(renderer: renderer, directory: directory)
        try Task.checkCancellation()
        previewGeneration += 1
      } catch is CancellationError {} catch {
        failed = true
        failureText = "Fixture preview unavailable"
      }
    }
  }

  func chooseSite(id: UUID?, name: String?) {
    placeName = nil
    siteID = id
    siteName = name
    UserDefaults.standard.set(id?.uuidString, forKey: "hex.currentSite.id")
    UserDefaults.standard.set(name, forKey: "hex.currentSite.name")
  }
  func dismissCapture() {
    endFinding()
    savedCapture = nil
    capturePhase = .idle
    placePicked = false
  }
  func clearAnswer() {
    answerTask?.cancel()
    questionGeneration = UUID()
    tapSelectionActive = false
    question = ""
    answerText = ""
    answering = false
    overlay?.stopSpeaking()
    overlay?.update(entities: [])
    overlay?.setMask(nil)
    presentation.reset()
    card = nil
    screenPins = []
    let router = router
    let perception = perception
    let driver = perceptionDriver
    driver?.resetSelection(enabled: perceptionEnabled)
    Task {
      await router.cancel()
      if driver == nil { await perception.clear() }
    }
  }
  func replayAnswer() { if !answerText.isEmpty { overlay?.speak(answerText) } }
  func pinCard() {
    card = nil
  }

  func beginTalking() {
    guard !isTalking else { return }
    isTalking = true
    perceptionDriver?.setEnabled(false)
    tapSelectionActive = false
    preparingVoice = true
    transcript = ""
    question = ""
    answerText = ""
    answering = false
    failed = false
    card = nil
    voiceTask?.cancel()
    voice.cancel()
    answerTask?.cancel()
    questionGeneration = UUID()
    let router = router
    Task { await router.cancel() }
    overlay?.stopSpeaking()
    let id = UUID()
    voiceGeneration = id
    voiceTask = Task {
      var accumulator = TranscriptAccumulator()
      do {
        let stream = try await voice.start()
        guard id == voiceGeneration, !Task.isCancelled else { return }
        preparingVoice = false
        if !isTalking { await voice.stop() }
        for try await result in stream {
          try Task.checkCancellation()
          guard id == voiceGeneration else { return }
          accumulator.receive(result)
          transcript = accumulator.text
        }
        guard id == voiceGeneration, !Task.isCancelled else { return }
        isTalking = false
        if !accumulator.text.isEmpty {
          ask(accumulator.text)
        } else {
          question = ""
          answering = false
        }
      } catch is CancellationError {} catch {
        if id == voiceGeneration {
          failed = true
          preparingVoice = false
          failureText = "Voice unavailable"
          question = ""
          answering = false
          isTalking = false
          voice.cancel()
        }
      }
    }
  }

  func endTalking() {
    guard isTalking else { return }
    isTalking = false
    if preparingVoice { return }
    question = transcript
    answering = true
    let id = voiceGeneration
    Task {
      guard id == voiceGeneration else { return }
      await voice.stop()
    }
  }

  func ask(_ text: String) {
    perceptionDriver?.setEnabled(false)
    tapSelectionActive = false
    question = text
    answerText = ""
    answering = true
    answerTask?.cancel()
    let id = UUID()
    questionGeneration = id
    presentation.reset()
    overlay?.update(entities: [])
    overlay?.stopSpeaking()
    answerTask = Task {
      guard id == questionGeneration, !Task.isCancelled else { return }
      await perceptionDriver?.waitUntilIdle()
      guard id == questionGeneration, !Task.isCancelled else { return }
      let request = AskRequest(id: id.uuidString, question: text)
      let stream = await router.ask(request)
      guard id == questionGeneration, !Task.isCancelled else { return }
      for await event in stream {
        guard id == questionGeneration, !Task.isCancelled else { return }
        presentation.receive(event)
        switch event {
        case .entity:
          overlay?.update(entities: presentation.entities)
          updatePins()
        case .speech(let text):
          answerText = text
          overlay?.speak(text)
        case .status(let status):
          failed = presentation.isUnavailable
          if failed {
            failureText = status.hasPrefix("Deep") ? "Cloud unavailable" : "Answer unavailable"
          }
        case .done:
          answering = false
          let selection = await perception.selection()
          guard id == questionGeneration else { return }
          highlight(selection)
        }
      }
    }
  }

  private func highlight(_ selection: SceneSelection) {
    // Use flat projected masks when the world outline renderer could not be built.
    guard (overlay as? RealityAnswerOverlay)?.worldSurfaceRenderer == nil,
      !capturePhase.isBusy, let view = arView
    else { return }
    let scale = min(
      1,
      1536
        / max(
          view.bounds.width * view.contentScaleFactor,
          view.bounds.height * view.contentScaleFactor))
    let outputWidth = max(1, Int((view.bounds.width * view.contentScaleFactor * scale).rounded()))
    let outputHeight = max(1, Int((view.bounds.height * view.contentScaleFactor * scale).rounded()))
    let masks = selection.masks
    let transform = selection.viewportToImage
    var projected: HighlightMask?
    for mask in masks {
      guard
        let next = HighlightMask.project(
          width: mask.width, height: mask.height,
          pixels: mask.pixels, viewportToImage: transform,
          outputWidth: outputWidth, outputHeight: outputHeight)
      else { continue }
      if projected == nil {
        projected = next
      } else {
        for i in next.pixels.indices {
          projected!.pixels[i] = max(projected!.pixels[i], next.pixels[i])
        }
      }
    }
    overlay?.setMask(projected)
  }

  func suspend() {
    // A paused camera may come back in other coordinates.
    if forDrone { invalidateSplatOrigin() }
    previewTask?.cancel()
    previewTask = nil
    frameFeed.setTrainedPreview(nil)
    perceptionDriver?.resetSelection(enabled: false)
    perceptionDriver?.setRenderer(nil)
    frameFeed.setPerceptionDriver(nil)
    let stoppedDriver = perceptionDriver
    replayTask?.cancel()
    replayTask = nil
    tapSelectionActive = false
    cameraReady = false
    isTalking = false
    preparingVoice = false
    voiceGeneration = UUID()
    questionGeneration = UUID()
    voiceTask?.cancel()
    voice.cancel()
    answerTask?.cancel()
    let router = router
    let perception = perception
    Task {
      await router.cancel()
      if stoppedDriver == nil { await perception.clear() }
    }
    if !usesLiveCapture && recording { toggleFixtureRecording() }
    recorder.stop()
    liveSplat?.stop()
    frameFeed.setPreview(nil)
    arView?.renderCallbacks.postProcess = nil
    overlay?.remove()
    overlay = nil
    arView = nil
    presentation.reset()
    screenPins = []
    card = nil
    answering = false
  }
}
