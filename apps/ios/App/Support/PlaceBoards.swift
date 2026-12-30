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
          var earlier = CaptureRow(LocalCapture(directory: other, upload: nil))
          earlier.visit = row.visit
          scans.append(earlier)
        }
        rooms.append(ScanPlace(id: .scene(scene), scans: scans))
      }
      let cloud = PhoneScan(scanId: UUID(), placeId: UUID(), name: "Library",
        startedAt: LaunchMode.current.date(), simulated: true)
      return rooms + ScanPlace.grouped([], history: [cloud])
    }
  }
#endif
