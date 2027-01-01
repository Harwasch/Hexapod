#if os(iOS) && canImport(ARKit)
  import DroneExplore
  import DroneKit
  import DroneMission
  import Foundation
  import Voice

  /// What the spin settles for the rest of the flight. Nil after a restart: then there is only a
  /// drone to land, with no scan and no place to report to.
  @MainActor private final class SpinRecord {
    let start: PreviewStart
    let registration: Data
    let place: @Sendable () async throws -> UUID
    let preview: PreviewSender
    let service: MissionService
    var lens: Lens?
    /// Metres between the phone's spin and the drone's own view of the room, measured. Nil until it
    /// is, and then no door is asked about: a guess could turn a glass door into an open one.
    var registrationError: Double?
    var doors: (any DoorWatch)?

    init(
      _ directory: URL, api: URL?, root: URL, jpeg: @escaping PreviewSender.JPEG,
      credential: @escaping @Sendable () async throws -> String
    ) throws {
      guard let spin = UUID(uuidString: directory.lastPathComponent) else {
        throw URLError(.badURL)
      }
      start = PreviewStart(scanId: UUID(), spinScanId: spin, name: "DJI Neo 2", simulated: false)
      registration = try JSONEncoder().encode(start)
      try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
      try registration.write(
        to: root.appendingPathComponent(start.scanId.uuidString + ".json"), options: .atomic)
      let place: @Sendable () async throws -> UUID = {
        for _ in 0..<8 {
          if let id = ScanVisit.read(directory)?.sceneID { return id }
          try await Task.sleep(for: .milliseconds(500))
        }
        throw URLError(.resourceUnavailable)
      }
      self.place = place
      let cellular = CellularPreview(api: api, scene: place, credential: credential)
      preview = PreviewSender(
        start: start, transport: cellular,
        weak: {
          let state = ProcessInfo.processInfo.thermalState
          return state == .serious || state == .critical
        }, jpeg: jpeg)
      service = MissionService(
        start: start, ground: OpenWire(api: api, scene: place, credential: credential),
        flight: cellular, jpeg: jpeg)
    }
  }

  extension DroneExplorer: OpeningRefusals {}

  extension DroneExplorer: FlightExplorer {
    /// Without a suspension, so no new map or mission comes between the wish and its price.
    func order(pose: PoseEstimate, telemetry: Telemetry, now: Double?) -> FlightOrder {
      let space = freeSpace()
      guard let now else {
        return FlightOrder(FlightWish(phase: .hover), space: space, home: currentReturnBudget)
      }
      let wish = self.wish(pose: pose, telemetry: telemetry, now: now)
      // A way home from an older picture starts where the drone no longer is.
      let route = homeRoute?.make(HomeQuote.init)
      return FlightOrder(
        wish, space: space, home: currentReturnBudget, route: route?.time == pose.time ? route : nil)
    }
  }

  /// The survey of one spin: the doors it has numbered stay numbered over a battery swap.
  private actor SpinDoors: DoorWatch {
    private var survey: OpeningSurvey?
    private let room: SpinRoom
    private let registrationError: Double
    init(_ room: SpinRoom, registrationError: Double) {
      (self.room, self.registrationError) = (room, registrationError)
    }
    /// Only the pictures count here, not the launch place.
    private func made() -> OpeningSurvey {
      OpeningSurvey(
        spin: SpinScan(
          vertices: [], triangles: [], keyframes: room.frames,
          launch: Pose(position: .zero, rotation: [0, 0, 0, 1])),
        registrationBound: registrationError)
    }
    func look(_ frame: DoorFrame) -> [SeenOpening] {
      if survey == nil { survey = made() }
      return survey?.observe(
        frame.depth, picture: frame.picture, mission: frame.mission, floor: frame.floor,
        kind: .door, profile: frame.profile, now: frame.now) ?? []
    }
  }

  @MainActor private final class SpinRecords { var current: SpinRecord? }

  extension DroneServices {
    /// For the real drone. Making this starts nothing: the camera is already the person's, the
    /// microphone waits for a press, and the radio for `mission(…).connect()`.
    ///
    /// The camera host owns consent, the ARSession, and the normal scan's start and finish. Finish
    /// must leave the phone in the same coordinate frame, and `holds` says whether it still is.
    static func neo(
      spin: DroneSpinRecorder, startRecording: @escaping @MainActor () async throws -> Void,
      finishRecording: @escaping @MainActor () async throws -> URL,
      holds: @escaping @MainActor () -> Bool, api: URL?, root: URL,
      credential: @escaping @Sendable () async throws -> String
    ) -> DroneServices {
      let records = SpinRecords()
      return DroneServices(
        capture: { progress in
          records.current = nil
          spin.start()
          try await startRecording()
          do {
            while true {
              try Task.checkCancellation()
              let fraction = spin.observe()
              progress(fraction)
              if fraction == 1 { break }
              try await Task.sleep(for: .milliseconds(60))
            }
          } catch {
            _ = try? await finishRecording()
            throw error
          }
          let directory = try await finishRecording()
          let room = try await spin.finish(directory: directory)
          records.current = try SpinRecord(
            directory, api: api, root: root, jpeg: CameraFrame.previewJPEG, credential: credential)
          return room
        }, phone: spin.phoneImage, placement: spin.placement, holds: holds, spot: spin.spot,
        plan: { words, site in
          await records.current?.service.plan(words, site: site) ?? .unclear(nil)
        }, voice: SpeechVoice(),
        mission: { flow, room in
          let record = records.current
          let explorer = DroneExplorer()
          if let record, record.doors == nil, let room, let error = record.registrationError {
            record.doors = SpinDoors(room, registrationError: error)
          }
          let mission = neoMission(
            flow: flow, room: room, explorer: explorer, preview: record?.preview,
            advisor: record?.service, map: { await explorer.missionMap() },
            doors: record?.doors)
          record?.lens = mission.profile.lens
          return mission
        },
        save: { urls, log, progress, waiting in
          guard let record = records.current, let lens = record.lens, let api else { throw DroneImportError.unmatched }
          let scan = record.start.scanId
          let logFile = root.appendingPathComponent(scan.uuidString + ".log")
          try await Task.detached {
            try JSONEncoder().encode(log).write(to: logFile, options: .atomic)
          }.value
          let queue = DroneArchiveQueue(
            transport: PhoneWiFi(base: api, credential: credential), scene: try await record.place(),
            sensor: nil, scan: scan, registration: record.registration)
          let usb = DroneUSB(
            queue: queue, root: root, device: record.start.name, simulated: false, lens: lens)
          try await usb.save(urls: urls, log: log, progress: progress, waiting: waiting)
        })
    }
  }

  enum DroneHost {
    /// What the camera screen's button opens. Nil where there is no camera to spin with: then the
    /// button opens the labelled simulation.
    @MainActor static func maker(_ model: CameraModel) -> (
      @MainActor () -> DroneConsole
    )? {
      guard model.usesLiveCapture, !LaunchMode.current.isUITest else { return nil }
      return { [weak model] in
        // ARKit's depth in a room is good to about 1%. Twice that until this phone is measured.
        let spin = DroneSpinRecorder(relativeDepthError: 0.02) { model?.arSession }
        let folder = FileManager.default.urls(
          for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return DroneConsole(
          services: .neo(
            spin: spin,
            startRecording: {
              guard let model else { throw CancellationError() }
              try await model.startDroneSpin()
            },
            finishRecording: {
              guard let model else { throw CancellationError() }
              return try await model.finishDroneSpin()
            }, holds: { model?.holdsDroneWorld == true },
            api: ServiceConfiguration(defaults: .standard).apiRoot,
            root: folder.appendingPathComponent("Drone"),
            credential: {
              let token = APICredentials.token
              guard !token.isEmpty else { throw APICredentials.CredentialError.unavailable }
              return token
            }))
      }
    }
  }
#endif
