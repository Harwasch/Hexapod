import Capture
import Foundation
import LiveSplat
import LiveLink

/// Explicit debug replay only. Exercise the same disk finalizer as the AR recorder,
/// preserving paired frame/depth records and a real fixture video, without camera permission.
enum FixtureCaptureRecording {
  static func stop(source: URL, destination: URL, details: CaptureDetails, room: UUID?) async throws -> URL {
    let latest = try await save(source: source, destination: destination, details: details)
    #if DEBUG
      if let room { try ScanVisit(sceneID: room, name: "Living room").save(latest) }
    #endif
    return latest
  }

  static func save(source: URL, destination: URL, details: CaptureDetails,
    startedAt: Date = Date()) async throws -> URL {
    RecordingDirectories.shared.begin(destination)
    defer { RecordingDirectories.shared.end(destination) }
    let disk = try await RecordingDiskWriter.create(
      directory: destination, device: "Simulated fixture", startedAt: startedAt)
    let journal = try SessionJournal(destination, device: "Simulated fixture", model: false, video: true)
    journal.record(.meshEnabled(false))
    let records = try await Task.detached {
      try Data(contentsOf: source.appendingPathComponent("frames.jsonl")).split(separator: 10)
        .map { try JSONDecoder().decode(CaptureFrame.self, from: Data($0)) }
    }.value
    for frame in records {
      let packet = try await Task.detached {
        var files: [RecordedFile] = []
        for reference in [frame.depth, frame.smoothedDepth].compactMap({ $0 }) {
          for name in [reference.file, reference.confidence] {
            guard CaptureBundleWriter.safeName(name) else { throw CaptureError.invalidFile }
            files.append(
              RecordedFile(
                name: name, data: try Data(contentsOf: source.appendingPathComponent(name))))
          }
        }
        return RecordingPacket.frame(frame, files)
      }.value
      try await disk.write(packet)
      journal.record(.frame(index: frame.index, time: frame.timestamp))
    }
    try await Task.detached {
      try FileManager.default.copyItem(
        at: source.appendingPathComponent("rgb.mov"),
        to: destination.appendingPathComponent("rgb.mov"))
    }.value
    try await disk.writeDetails(details)
    journal.record(.finish)
    try journal.seal()
    try await disk.finish()
    SessionJournal.note(.saved, in: destination)
    #if DEBUG
      if LaunchMode.current.isUITest {
        try ScanSidecars(capture: destination).save(simulatedRoom(), coverage: MeshCoverage())
      }
    #endif
    return destination
  }

  #if DEBUG
    // Run 51656399423 spent 39 s on the saving screen with eleven older visits
    // ahead of publication. Start them once at preview and join only in Places.
    @MainActor final class BoardHistory {
      static let shared = BoardHistory()
      let room = UUID()
      private var visits: Task<Void, Error>?

      func prepare(source: URL, root: URL, siteID: UUID?) {
        guard visits == nil else { return }
        visits = Task(priority: .utility) { [room] in
          try await history(source: source, root: root, siteID: siteID, room: room)
        }
      }

      func waitUntilReady() async throws { try await visits?.value }
    }

    /// Older visits for the board review use the same disk path as a normal fixture recording.
    private static func history(source: URL, root: URL, siteID: UUID?, room: UUID) async throws {
      let groups = [("Living room", room, 5), ("Back garden", UUID(), 3),
        ("Garage", UUID(), 1), ("Workshop", UUID(), 2)]
      for (index, group) in groups.enumerated() {
        let (name, scene, count) = group
        for i in 0..<count {
          let folder = root.appendingPathComponent(UUID().uuidString)
          let details = CaptureDetails(siteName: name, siteID: siteID, duration: i == 0 ? 130 : 58)
          let day = 1 + index + 6 * i
          _ = try await save(source: source, destination: folder, details: details,
            startedAt: Date().addingTimeInterval(-Double(day) * 86400))
          let quality: ScanQuality = name == "Workshop" && i == 0 ? .high : (i == 0 ? .max : .fast)
          try ScanVisit(sceneID: scene, name: name, quality: quality).save(folder)
          let local = LocalCapture(directory: folder, upload: nil)
          _ = try await InProcessFixtureCaptureAPI.shared.store(local, siteName: name, siteID: siteID)
          if quality != .high {
            _ = try await InProcessFixtureCaptureAPI.shared.refine(local)
          }
        }
      }
    }

    /// The yard replay predates classified anchors. A closed, labelled room
    /// makes a missing ceiling cut easy to spot in the simulator screenshots.
    static func simulatedRoom() -> ScanMesh {
      var mesh = ScanMesh()
      func quad(_ a: SIMD3<Float>, _ u: SIMD3<Float>, _ v: SIMD3<Float>, _ kind: UInt8) {
        mesh.append(
          ScanMesh(
            vertices: [a, a + u, a + u + v, a + v],
            faces: [
              .init(SIMD3(0, 1, 2), classification: kind),
              .init(SIMD3(0, 2, 3), classification: kind),
            ]))
      }
      func box(_ a: SIMD3<Float>, _ size: SIMD3<Float>, room: Bool) {
        let x = SIMD3(size.x, 0, 0)
        let y = SIMD3(0, size.y, 0)
        let z = SIMD3(0, 0, size.z)
        quad(a, x, z, room ? 2 : 4)
        quad(a + y, x, z, room ? 3 : 4)
        for p in [a, a + x] { quad(p, y, z, room ? 1 : 4) }
        for p in [a, a + z] { quad(p, x, y, room ? 1 : 4) }
      }
      box(SIMD3(-2, -1, -1.5), SIMD3(4, 2.5, 3), room: true)
      box(SIMD3(-1, -1, -0.5), SIMD3(1.8, 0.8, 1), room: false)
      return mesh
    }
  #endif
}
