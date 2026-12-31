import Foundation

/// One connected owner in this process. Route identifiers are not peer authentication.
final class RadioOwner: @unchecked Sendable {
  static let shared = RadioOwner()
  private let lock = NSLock()
  private var owner: UUID?
  func acquire(_ id: UUID) -> Bool {
    lock.withLock {
      guard owner == nil else { return false }
      owner = id
      return true
    }
  }
  func release(_ id: UUID) {
    lock.withLock { if owner == id { owner = nil } }
  }
}

/// Write before submitting take-off. A crash, unreadable file or failed deletion cannot
/// turn pending flight into a fresh launch authorization. No network credentials are stored.
struct RecoveryJournal: Sendable {
  let file: URL?
  static var device: Self {
    let directory = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)
      .first ?? URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
    return Self(file: directory.appendingPathComponent("neo2.pending"))
  }
  func pending() throws -> Bytes? {
    guard let file else { return nil }
    do {
      let data = try Data(contentsOf: file)
      guard data.count == 23, data.prefix(3).elementsEqual([0, 0, 36]) else {
        throw DroneFailure.refused("Recovery data")
      }
      return Bytes(data)
    } catch CocoaError.fileReadNoSuchFile { return nil }
  }
  func mark(_ peer: Bytes) throws {
    guard peer.count == 23, peer.prefix(3).elementsEqual([0, 0, 36]) else {
      throw DroneFailure.refused("Missing aircraft")
    }
    guard let file else { return }
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(),
      withIntermediateDirectories: true)
    try Data(peer).write(to: file, options: .atomic)
  }
  func clear() throws {
    if let file { try FileManager.default.removeItem(at: file) }
  }
}

/// An opaque receipt for one unresolved flight. Keep it with the local recovery
/// screen. It cannot be persisted, reconstructed from aircraft data or reused.
public final class UnresolvedFlight: Sendable {
  init() {}
}
