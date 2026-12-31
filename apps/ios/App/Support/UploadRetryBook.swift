import Foundation
import Upload

/// Per-upload automatic retry record, kept next to upload.json. One bad upload can
/// never hold the queue: automatic attempts back off up to a cap, and a terminal
/// server answer or an upload older than `maxAge` stops them. The local scan and
/// its archive stay; the row shows Failed with a manual retry, which starts over.
struct UploadRetryBook: Codable, Equatable, Sendable {
  static let file = "retry.json"
  static let maxAge: TimeInterval = 7 * 24 * 3600
  static let base: TimeInterval = 30
  static let cap: TimeInterval = 6 * 3600

  enum Decision: Equatable { case run, wait(until: Date), failed(String) }

  var started: Date
  var failures = 0
  var nextAttempt: Date?
  var serverDelay: Bool?
  var unavailable: Bool?
  var gaveUp: String?

  init(started: Date) { self.started = started }

  func decide(now: Date, manual: Bool) -> Decision {
    if manual { return .run }
    if let gaveUp { return .failed(gaveUp) }
    if now.timeIntervalSince(started) > Self.maxAge { return .failed("expired") }
    if let nextAttempt, nextAttempt > now { return .wait(until: nextAttempt) }
    return .run
  }

  /// A manual retry is a new chance: fresh age, no back-off.
  mutating func restart(now: Date) {
    self = UploadRetryBook(started: now)
  }

  mutating func failed(_ error: any Error, now: Date) {
    failures += 1
    serverDelay = nil
    unavailable = nil
    if Self.terminal(error) {
      gaveUp = "rejected"
    } else if now.timeIntervalSince(started) > Self.maxAge {
      gaveUp = "expired"
    } else {
      let delay = min(Self.cap, Self.base * pow(2, Double(min(failures - 1, 20))))
      if let outage = error as? UploadOutage {
        serverDelay = true
        unavailable = outage.database
        let jitter = Double.random(in: 0...min(15, delay / 4))
        let seconds = outage.seconds.map { Double(max(0, $0)) } ?? (delay + jitter)
        nextAttempt = now.addingTimeInterval(min(Self.cap, seconds))
      } else {
        nextAttempt = now.addingTimeInterval(delay)
      }
    }
  }

  /// The server will never take this upload as it is (stale, gone, conflicting or
  /// malformed). Credentials and site choice are fixable and never terminal.
  static func terminal(_ error: any Error) -> Bool {
    if case UploadError.http(let status, _) = error { return [404, 409, 410, 422].contains(status) }
    if case UploadError.missingLocation = error { return false }
    if case UploadError.missingCredentials = error { return false }
    return UploadError.isPermanent(error)
  }

  static func load(_ directory: URL) -> UploadRetryBook? {
    guard let data = try? Data(contentsOf: directory.appendingPathComponent(file)) else { return nil }
    return try? JSONDecoder().decode(UploadRetryBook.self, from: data)
  }

  /// Uploads from builds without a book date from their upload.json.
  static func current(_ directory: URL, now: Date) -> UploadRetryBook {
    if let book = load(directory) { return book }
    let state = directory.appendingPathComponent("upload.json")
    let created = (try? state.resourceValues(forKeys: [.creationDateKey]).creationDate)
      ?? (try? FileManager.default.attributesOfItem(atPath: state.path)[.modificationDate] as? Date)
    return UploadRetryBook(started: min(created ?? now, now))
  }

  func save(_ directory: URL) {
    do {
      try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
      try JSONEncoder().encode(self).write(to: directory.appendingPathComponent(Self.file), options: .atomic)
    } catch { NSLog("Upload retry record not saved") }
  }

  static func clear(_ directory: URL) {
    try? FileManager.default.removeItem(at: directory.appendingPathComponent(file))
  }
}

/// One wake per active account. A new pass rediscovers all later deadlines on disk.
@MainActor final class UploadWake {
  private var deadline: Date?
  private var work: Task<Void, Never>?

  func cancel() {
    work?.cancel()
    work = nil
    deadline = nil
  }

  func schedule(_ date: Date, resume: @escaping @MainActor () async -> Void) {
    if let deadline, deadline <= date { return }
    cancel()
    deadline = date
    work = Task { [weak self] in
      do { try await Task.sleep(for: .seconds(max(0, date.timeIntervalSinceNow))) } catch { return }
      guard !Task.isCancelled, let self else { return }
      self.deadline = nil
      self.work = nil
      await resume()
    }
  }
}
