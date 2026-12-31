#if DEBUG
  import Foundation
  import Globe
  import LiveSplat
  import Upload

  /// Isolated from the inventory, queue and recovery sweep. Only the yard
  /// provider with an explicit screenshot request can select these inputs.
  enum PlaceBoards {
    static var enabled: Bool {
      LaunchMode.current.usesFixtureProviders && ProcessInfo.processInfo.arguments.contains("-uiTestPlaceStates")
    }

    static func make() async throws -> [ScanPlace] {
      guard enabled else { return [] }
      let root = LaunchMode.current.captureRoot.deletingLastPathComponent()
        .appendingPathComponent("PlaceBoards/Captures")
      return try rooms(in: root)
    }

    static func snapshot(_ place: ScanPlace, camera: UUID) -> PlaceSnapshot? {
      guard case .scene(let scene) = place.id else { return nil }
      let now = LaunchMode.current.date()
      let visits = place.scans.enumerated().compactMap { index, row -> PlaceSnapshot.Scan? in
        guard let id = row.local.upload?.bundleID else { return nil }
        let date = now.addingTimeInterval(index == 0 ? -172800 : -518400)
        return PlaceSnapshot.Scan(id: id, startedAt: date, stoppedAt: date.addingTimeInterval(90))
      }
      let events = (1...18).map { index in
        let kind = ["entered", "moved", "alert"][index % 3]
        let label = ["Person", "Box", "Door"][index % 3]
        let date = now.addingTimeInterval(Double(-index * 31000)).ISO8601Format()
        return """
          {"id":"\(UUID())","kind":"\(kind)","time":"\(date)","sensorId":"\(camera)",
           "payload":{"label":"\(label)","alertId":"fixture"}}
          """
      }.joined(separator: ",")
      guard let marks = try? PlaceFeed.decode([PlaceSnapshot.Event].self, Data("[\(events)]".utf8))
      else { return nil }
      return PlaceSnapshot(scene: .init(id: scene, simulated: true),
        sensors: [.init(id: camera, name: "Shelf", kind: "camera", simulated: true)],
        elements: [], scans: visits, events: marks)
    }

    static func rooms(in root: URL) throws -> [ScanPlace] {
      var rooms = [ScanPlace(id: .scene(UUID()), scans: [])]
      for title in ["Studio", "Landing", "Attic", "Den", "Hall", "Loft", "Alcove", "Workshop"] {
        var upload = try UploadState(name: title, totalBytes: 16 << 20)
        upload.partSize = 8 << 20
        try upload.acknowledge(part: 1, etag: "fixture")
        upload.storedInCloud = title != "Landing"
        let directory = root.appendingPathComponent(title)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        if title == "Alcove" {
          try Data().write(to: directory.appendingPathComponent("frames.jsonl"))
        } else {
          try ScanSidecars(capture: directory).save(FixtureCaptureRecording.simulatedRoom(), coverage: MeshCoverage())
        }
        let local = LocalCapture(directory: directory, upload: title == "Studio" ? nil : upload)
        var row = CaptureRow(local)
        let scene = UUID()
        row.visit = ScanVisit(sceneID: scene, name: title)
        if title == "Loft" { row.serverUnavailable = true }
        let catalog: String
        switch title {
        case "Attic": catalog = #"{"status":"in-progress","jobs":[{"status":"in-progress","createdAt":"2026","steps":[]}]}"#
        case "Den": catalog = #"{"status":"error","jobs":[]}"#
        default: catalog = #"{"status":"complete","jobs":[]}"#
        }
        if title != "Studio" && title != "Landing" && title != "Loft" {
          row.remote = try JSONDecoder().decode(CatalogCaptureState.self, from: Data(catalog.utf8))
        }
        var scans = [row]
        if title == "Workshop" {
          let other = root.appendingPathComponent("Earlier")
          try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
          try ScanSidecars(capture: other).save(FixtureCaptureRecording.simulatedRoom(), coverage: MeshCoverage())
          let previous = try UploadState(name: title, totalBytes: 16 << 20)
          var earlier = CaptureRow(LocalCapture(directory: other, upload: previous))
          earlier.visit = row.visit
          scans.append(earlier)
        }
        rooms.append(ScanPlace(id: .scene(scene), scans: scans))
      }
      let cloud = PhoneScan(scanId: UUID(), placeId: library, name: "Library",
        startedAt: LaunchMode.current.date(), simulated: true)
      return rooms + ScanPlace.grouped([], history: [cloud])
    }
  }
#endif
