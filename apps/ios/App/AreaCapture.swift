#if os(iOS)
  import Capture
  import CoreLocation
  import RealityKit
  import Observation
  import SwiftUI
  import UIKit

  @MainActor enum ModelCapabilities {
    static func available(_ engine: ModelEngine) -> Bool {
      #if targetEnvironment(simulator)
      return false
      #else
      guard #available(iOS 26.0, *) else { return false }
      switch engine {
      case .triangles: return ARCameraView.supportsTriangles
      case .area: return ObjectCaptureSession.isSupported
      }
      #endif
    }
  }

  @MainActor @Observable
  final class AreaCapture: NSObject, @preconcurrency CLLocationManagerDelegate {
    private(set) var session: ObjectCaptureSession?
    private(set) var saving = false
    private var writer: AreaWriter?
    private var started = Date()
    private var seen = Set<String>()
    private let location = CLLocationManager()
    private var fixes: [CaptureLocation] = []
    private var task: Task<Void, Never>?

    func start(model: CameraModel) {
      guard session == nil, !saving, ModelCapabilities.available(.area) else { return }
      model.yieldCamera()
      let directory = LaunchMode.current.captureRoot.appendingPathComponent(UUID().uuidString)
      RecordingDirectories.shared.begin(directory)
      do {
        let writer = try AreaWriter(directory: directory, device: UIDevice.current.model)
        self.writer = writer
        let capture = ObjectCaptureSession()
        ModelQueue.shared.trackCamera(capture)
        session = capture
        seen = []
        fixes = []
        location.delegate = self
        if [.authorizedAlways, .authorizedWhenInUse].contains(location.authorizationStatus) {
          location.startUpdatingLocation()
        }
        var configuration = ObjectCaptureSession.Configuration()
        configuration.checkpointDirectory = writer.checkpoints
        capture.start(imagesDirectory: writer.images, configuration: configuration)
        started = Date()
        task = Task {
          // Include the current state in case start() completed synchronously.
          handle(capture.state, model: model)
          guard session === capture else { return }
          for await state in capture.stateUpdates {
            guard session === capture else { break }
            handle(state, model: model)
            if session == nil { break }
          }
        }
      } catch {
        RecordingDirectories.shared.end(directory)
        model.areaFailed(error)
      }
    }

    func observe() {
      guard let session, let writer else { return }
      writer.journal.record(
        .area(
          state: String(describing: session.state),
          shots: session.numberOfShotsTaken,
          feedback: session.feedback.map { String(describing: $0) }.sorted()))
      for name in (try? FileManager.default.contentsOfDirectory(atPath: writer.images.path)) ?? []
      where seen.insert(name).inserted { writer.journal.record(.original(name)) }
    }

    private func handle(_ state: ObjectCaptureSession.CaptureState, model: CameraModel) {
      guard let session, let writer else { return }
      observe()
      switch state {
      case .ready:
        if session.state == .ready { session.startCapturing() }
      case .capturing: break
      case .completed:
        saving = true
        self.session = nil
        location.stopUpdatingLocation()
        writer.journal.record(.finish)
        let details = CaptureDetails(
          siteName: model.siteName, siteID: model.siteID,
          duration: Date().timeIntervalSince(started))
        Task { [fixes] in
          defer { release(writer) }
          do {
            let manifest = try await writer.publish(details: details, locations: fixes)
            model.areaSaved(writer.directory, duration: details.duration, manifest: manifest)
          } catch {
            writer.journal.record(.error(stage: "areaExport", code: ModelDiagnostics.reason(error)))
            try? writer.journal.seal()
            let local = LocalCapture(directory: writer.directory, upload: nil)
            if local.frozenArea && local.interrupted {
              model.areaSaved(writer.directory, duration: details.duration, manifest: nil)
            } else {
              model.areaFailed(error)
            }
          }
        }
      case .failed(let error):
        writer.journal.record(.error(stage: "area", code: ModelDiagnostics.reason(error)))
        try? writer.journal.seal()
        release(writer)
        model.areaFailed(error)
      default: break
      }
    }

    private func release(_ writer: AreaWriter) {
      location.stopUpdatingLocation()
      RecordingDirectories.shared.end(writer.directory)
      self.writer = nil
      session = nil
      saving = false
      task = nil
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
      for fix in locations {
        fixes.append(
          CaptureLocation(
            timestamp: fix.timestamp.timeIntervalSince1970,
            latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude,
            altitudeM: fix.altitude,
            horizontalAccuracyM: fix.horizontalAccuracy, verticalAccuracyM: fix.verticalAccuracy))
      }
    }
  }

  @MainActor struct AreaSurface: View {
    let owner: AreaCapture
    let session: ObjectCaptureSession
    @Environment(\.scenePhase) private var phase
    var body: some View {
      ObjectCaptureView(session: session).hideObjectReticle(true)
        .ignoresSafeArea()
        .overlay(alignment: .bottom) {
          HStack(spacing: 24) {
            Button {
              session.cancel()
            } label: {
              Image(systemName: "xmark").frame(width: 48, height: 48)
            }.accessibilityLabel("Cancel capture")
            Button {
              session.finish()
            } label: {
              ZStack {
                Circle().stroke(.white, lineWidth: 3).frame(width: 74, height: 74)
                RoundedRectangle(cornerRadius: 8).fill(HexStyle.amber).frame(width: 30, height: 30)
              }
            }.disabled(session.state != .capturing || session.numberOfShotsTaken == 0)
              .accessibilityLabel("Finish area").accessibilityIdentifier("area.finish")
            Button {
              owner.writerRequest()
              session.requestImageCapture()
            } label: {
              Image(systemName: "camera.shutter.button.fill").frame(width: 48, height: 48)
            }.disabled(!session.canRequestImageCapture).accessibilityLabel("Shutter")
          }.font(.title2).padding(12).background(.ultraThinMaterial, in: Capsule()).padding(
            .bottom, 12)
        }
        .onChange(of: session.numberOfShotsTaken) { _, _ in owner.observe() }
        .onChange(of: session.feedback) { _, _ in owner.observe() }
        .onChange(of: phase) { _, phase in
          guard session.state == .capturing else { return }
          if phase == .active {
            if session.isPaused { session.resume() }
          } else if !session.isPaused {
            session.pause()
          }
        }
        .keepScreenAwake(true)
    }
  }

  extension AreaCapture {
    func writerRequest() {
      writer?.journal.record(
        .area(state: "manual", shots: session?.numberOfShotsTaken ?? 0, feedback: []))
    }
  }
#endif
