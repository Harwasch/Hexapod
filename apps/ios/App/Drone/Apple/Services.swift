#if os(iOS) && canImport(ARKit)
  import DroneExplore
  import DroneKit
  import DroneMission
  import Foundation
  import Voice

  extension DroneServices {
    /// The camera host owns consent, the active ARSession, and the normal scan's start and
    /// finish handlers. Finish must leave the phone in the same coordinate frame for placement.
    static func neo(
      spin: DroneSpinRecorder, startRecording: @escaping @MainActor () async throws -> Void,
      finishRecording: @escaping @MainActor () async throws -> URL,
      spinID: UUID, scene: UUID, heading: @escaping @MainActor () -> Double,
      tracker: @escaping @MainActor () -> any DroneTracking,
      explorer: @escaping @MainActor () -> any DroneExploring,
      map:
        @escaping @MainActor (any DroneExploring) -> (
          @Sendable () async -> (any MissionMap & Sendable)?
        )? = { explorer in
          (explorer as? DroneExplorer).map { explorer in { await explorer.missionMap() } }
        },
      voice: (any VoiceInput)? = SpeechVoice(),
      recordingLens: Lens, api: URL, root: URL,
      weak: @escaping @Sendable () -> Bool,
      credential: @escaping @Sendable () async throws -> String
    ) throws -> DroneServices {
      let scan = UUID()
      let start = PreviewStart(
        scanId: scan, spinScanId: spinID, name: "DJI Neo 2", simulated: false)
      let fm = FileManager.default
      try fm.createDirectory(at: root, withIntermediateDirectories: true)
      let startData = try JSONEncoder().encode(start)
      try startData.write(
        to: root.appendingPathComponent(scan.uuidString + ".json"), options: .atomic)
      let cellular = CellularPreview(api: api, scene: scene, credential: credential)
      let preview = PreviewSender(
        start: start, transport: cellular, weak: weak, jpeg: CameraFrame.previewJPEG)
      let service = MissionService(
        start: start, ground: OpenWire(api: api, scene: scene, credential: credential),
        flight: cellular, jpeg: CameraFrame.previewJPEG)
      let wifi = PhoneWiFi(base: api, credential: credential)
      return DroneServices(
        capture: { progress in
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
          return try await spin.finish(directory: directory)
        }, phone: spin.phoneImage, placement: { spin.placement(heading: heading()) },
        spot: spin.spot, plan: { words, site in await service.plan(words, site: site) },
        voice: voice,
        mission: { flow, room in
          let mapper = explorer()
          return neoMission(
            flow: flow, room: room, tracker: tracker(), explorer: mapper, preview: preview,
            advisor: service, map: map(mapper))
        },
        save: { urls, log, progress, waiting in
          let logFile = root.appendingPathComponent(scan.uuidString + ".log")
          try await Task.detached {
            try JSONEncoder().encode(log).write(to: logFile, options: .atomic)
          }.value
          let queue = DroneArchiveQueue(
            transport: wifi, scene: scene, sensor: nil, scan: scan, registration: startData)
          let usb = DroneUSB(
            queue: queue, root: root, device: start.name, simulated: start.simulated,
            lens: recordingLens)
          try await usb.save(urls: urls, log: log, progress: progress, waiting: waiting)
        })
    }
  }
#endif
