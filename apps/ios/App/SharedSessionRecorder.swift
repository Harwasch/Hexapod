#if canImport(ARKit) && os(iOS)
  import Capture
  import CoreLocation
  #if canImport(LiveKit)
    import LiveLink
  #endif
  import Darwin
  import Foundation

  /// MainActor owns controls and location only; ingress never calls back into the UI.
  @MainActor
  final class SharedSessionRecorder: NSObject, RecordingControl,
    @preconcurrency CLLocationManagerDelegate
  {
    nonisolated let ingress = ScanIngress()
    private(set) var isRecording = false {
      didSet { RoomActivity.shared.setRecording(isRecording) }
    }
    var captureDetails: (() -> CaptureDetails)?
    var onPhase: ((CapturePhase) -> Void)?
    var onChange: ((Bool, Bool) -> Void)?
    var enableMesh: (() -> Void)?
    var pauseModelCamera: (() -> Void)?
    var model = false
    var targetScene: UUID?
    /// The AR world this scan starts in, read when the room's start call is built.
    var scanSession: (() -> ScanSession?)?
    /// The folder of the scan being recorded or saved, until reset.
    var recordingDirectory: URL? { directory }
    var recordVideo: Bool { !model || UserDefaults.standard.bool(forKey: "model.video") }
    var mesh: MeshScan?
    private var writer: BackgroundWriter<ScanPacket>?
    private(set) var worker: ScanRecordingWorker?
    private var directory: URL?
    private var finishing = false
    private var starting: Task<Void, Never>?
    private var generation = UUID()
    private var previewTask: Task<Void, Never>?
    private var segments: LiveSegments?
    private lazy var location = CLLocationManager()

    func toggleRecording() {
      if isRecording {
        // Stop ends everything: the live room, the preview and (once saved) the camera.
        stop()
        return
      }
      guard !finishing else { return }
      endPreview()
      let target = targetScene
      targetScene = nil
      finishing = true
      onPhase?(.starting)
      let id = UUID()
      generation = id
      let directory = RecordingDirectories.shared.reserve { LaunchMode.current.captureRoot }
      starting = Task {
        defer { if generation == id { starting = nil } }
        defer { if self.directory != directory { RecordingDirectories.shared.end(directory) } }
        guard generation == id, !Task.isCancelled else { return }
        do {
          var system = utsname()
          uname(&system)
          let device = withUnsafeBytes(of: &system.machine) {
            String(decoding: $0.prefix(while: { $0 != 0 }), as: UTF8.self)
          }
          let video = recordVideo
          // The initial phase callback may precede session.configuration.
          // Retry that missed request and wait for depth on the new stream.
          let deadline = ContinuousClock.now + .seconds(12)
          while true {
            let status = ingress.camera.readiness(model: model)
            if status == .ready { break }
            guard ContinuousClock.now < deadline else { throw status }
            if status == .waitingForMesh { enableMesh?() }
            try await Task.sleep(for: .milliseconds(50))
          }
          let worker = try await ScanRecordingWorker.create(directory: directory, device: device,
            model: model, recordVideo: video, target: target)
          worker.journal.record(.meshEnabled(ingress.camera.usesMesh))
          await ingress.camera.holdExposure(model: model)
          guard generation == id, !Task.isCancelled else {
            ingress.camera.releaseExposure()
            return
          }
          let status = ingress.camera.readiness(model: model)
          guard status == .ready else { throw status }
          let writer = BackgroundWriter<ScanPacket>(capacity: 4) { [ingress] packet in
            do {
              if try await worker.write(packet) { ingress.beganTimeline() }
            } catch {
              worker.journal.record(.error(stage: "write", code: ModelDiagnostics.reason(error)))
              throw error
            }
          }
          self.worker = worker
          self.writer = writer
          self.directory = directory
          let uplink = ScanUplink()
          uplink.monitorPath()
          ingress.start(writer, video: video, journal: worker.journal)
          finishing = false
          isRecording = true
          location.delegate = self
          if [.authorizedAlways, .authorizedWhenInUse].contains(location.authorizationStatus) {
            location.startUpdatingLocation()
            if CLLocationManager.headingAvailable() { location.startUpdatingHeading() }
          }
          onChange?(true, false)
          onPhase?(.recording(Date()))
          #if canImport(LiveKit)
            if let scanID = UUID(uuidString: directory.lastPathComponent) {
              previewTask = RoomPublisher.start(scanID: scanID, uplink: uplink, ingress: ingress, directory: directory,
                target: target, session: { [weak self] in self?.scanSession?() }) { [weak self] in
                guard let manager = self?.location,
                  [.authorizedAlways, .authorizedWhenInUse].contains(manager.authorizationStatus),
                  let fix = manager.location, (0...150).contains(fix.horizontalAccuracy),
                  abs(fix.timestamp.timeIntervalSinceNow) < 30 else { return nil }
                // Heading and its accuracy always travel with the fix (invalid ones are dropped).
                let heading = manager.heading
                return PlaceLocation(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude,
                  horizontalAccuracyM: fix.horizontalAccuracy,
                  headingDeg: heading.flatMap { $0.trueHeading >= 0 ? $0.trueHeading : nil },
                  headingAccuracyDeg: heading?.headingAccuracy)
              }
              // Only a scan with a live room has a server-side scan to add members to.
              let config = ServiceConfiguration(defaults: .standard)
              if previewTask != nil, !LaunchMode.current.isUITest, let api = config.apiRoot,
                !config.writeToken.isEmpty {
                let state = LocalCapture(directory: directory, upload: nil).uploadDirectory
                let live = LiveSegments(bundle: directory, bundleID: scanID, api: api,
                  token: { config.writeToken },
                  control: AccountUploadTransport(inner: PhoneHistory.UploadTransport(),
                    directory: state, binding: config.scope),
                  uplink: uplink)
                segments = live
                await worker.upload(live)
              }
            }
          #endif
        } catch {
          if generation == id {
            ModelDiagnostics.failure(error, stage: "start", directory: directory)
            fail(error)
          }
        }
      }
    }
    func pollFailure() { if writer?.hasFailed == true { stop() } }
    /// Before the archive is built: what has not finished uploading travels in it.
    @discardableResult private func endSegments() -> Task<Void, Never>? {
      guard let live = segments else { return nil }
      segments = nil
      return Task { await live.stop() }
    }
    @discardableResult private func endPreview() -> Task<Void, Never>? {
      let stopping = endSegments()
      RoomActivity.shared.begin(nil)
      previewTask?.cancel()
      previewTask = nil
      ingress.stop()
      return stopping
    }
    func stop() {
      #if canImport(LiveKit)
        PlacePrompt.shared.end()
      #endif
      let finishRoom = model && previewTask != nil
      let pendingSegments = endPreview()
      if starting != nil {
        generation = UUID()
        starting?.cancel()
        starting = nil
        finishing = false
        onPhase?(.idle)
      }
      guard isRecording else { return }
      isRecording = false
      location.stopUpdatingLocation()
      location.stopUpdatingHeading()
      let settings = ingress.camera.settings
      mesh?.stop()
      let scan = mesh
      mesh = nil
      onChange?(false, false)
      guard let worker, let writer, let directory else {
        ModelDiagnostics.failure(CaptureError.recordingFailed, stage: "stop", directory: self.directory)
        fail(CaptureError.recordingFailed)
        return
      }
      finishing = true
      onPhase?(.stopping)
      let details = captureDetails?()
      let interrupted = ingress.wasInterrupted
      let background = CaptureBackgroundTask("Save local scan")
      Task {
        defer { background.end() }
        // Do not reconfigure the camera under an outstanding shutter.
        if let scan { await scan.drainShutter() }
        else { worker.journal.record(.finish) }
        ingress.camera.releaseExposure()
        if model { pauseModelCamera?() }
        let diagnostics = await scan?.save(for: directory) ?? ModelDiagnostics()
        var stage = "write"
        do {
          await pendingSegments?.value
          try await writer.close()
          stage = "finish"
          let saved = try await worker.finish(details: details, settings: settings,
            diagnostics: diagnostics, interrupted: interrupted)
          if !saved { endPreview() }
          reset()
          onPhase?(saved ? .saved(directory) : .idle)
          // Model bypasses the quality sheet. Its Stop still belongs to this scan.
          if finishRoom {
            Task.detached(priority: .utility) {
              await SceneHTTP.finishRoom(directory, configuration: ServiceConfiguration(defaults: .standard))
            }
          }
        } catch {
          ModelDiagnostics.failure(error, stage: stage, directory: directory)
          switch await worker.recover(details: details) {
          case .saved:
            reset()
            onPhase?(.saved(directory))
          case .deferred:
            reset()
            onPhase?(.idle)
          case .failed: fail(error)
          }
        }
      }
    }
    private func fail(_ error: any Error) {
      endSegments()
      RoomActivity.shared.begin(nil)
      previewTask?.cancel()
      previewTask = nil
      ingress.stop()
      ingress.camera.releaseExposure()
      location.stopUpdatingLocation()
      location.stopUpdatingHeading()
      reset()
      onChange?(false, true)
      onPhase?(.recorderFailure(error))
    }
    private func reset() {
      generation = UUID()
      starting?.cancel()
      starting = nil
      isRecording = false
      finishing = false
      writer = nil
      worker = nil
      if let directory { RecordingDirectories.shared.end(directory) }
      directory = nil
    }
    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
      guard isRecording else { return }
      for fix in locations {
        ingress.location(
          CaptureLocation(
            timestamp: fix.timestamp.timeIntervalSince1970,
            latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude,
            altitudeM: fix.altitude,
            horizontalAccuracyM: fix.horizontalAccuracy, verticalAccuracyM: fix.verticalAccuracy))
      }
    }
    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
      worker?.journal.record(.error(stage: "location", code: ModelDiagnostics.reason(error)))
    }
  }
#endif
