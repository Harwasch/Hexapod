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
