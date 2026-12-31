import DroneKit
import Foundation

/// Which flight has not been seen to end. Written before take-off and removed only once the
/// guard confirms the ground, so a crash, a restart or a flat phone cannot forget a drone in the air.
struct FlightJournal: Sendable {
  struct Record: Codable, Sendable, Equatable {
    var model: String
    var leg: Int
  }
  let file: URL
  static var device: Self {
    let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)
    return Self(
      file: (folder.first ?? URL(fileURLWithPath: NSHomeDirectory())).appendingPathComponent(
        "drone.flight"))
  }

  /// A file that cannot be read still means a flight is unresolved.
  func pending() -> Record? {
    guard FileManager.default.fileExists(atPath: file.path) else { return nil }
    let record = (try? Data(contentsOf: file)).flatMap {
      try? JSONDecoder().decode(Record.self, from: $0)
    }
    return record ?? Record(model: "", leg: 0)
  }
  func mark(_ record: Record) throws {
    try FileManager.default.createDirectory(
      at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try JSONEncoder().encode(record).write(to: file, options: .atomic)
  }
  func clear() throws {
    guard FileManager.default.fileExists(atPath: file.path) else { return }
    try FileManager.default.removeItem(at: file)
  }
}

@MainActor protocol BackgroundTime: Sendable {
  func begin(_ expired: @escaping @MainActor @Sendable () -> Void) -> Int?
  func end(_ id: Int)
}

/// Borrows the seconds iOS grants after the app leaves the screen and gives them back once the
/// drone is down. Suspension can still win: then the journal brings the landing back on the next open.
@MainActor final class LandingHold {
  private let time: any BackgroundTime
  private var token: Int?
  init(_ time: any BackgroundTime) { self.time = time }

  func keep(until mission: DroneMission) {
    guard token == nil, let id = time.begin({ [weak self] in self?.release() }) else { return }
    token = id
    Task {
      await mission.resolved()
      if token == id { release() }
    }
  }
  private func release() {
    guard let id = token else { return }
    token = nil
    time.end(id)
  }
}
