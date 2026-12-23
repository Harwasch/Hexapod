import Foundation

/// The uploader's in-memory view of its part PUTs between API calls. Pure: the uploader
/// owns the clock and the URL session, so Linux tests drive every transition.
///
/// The uploader waits while parts are outstanding and plans the next window only once
/// every callback has arrived. That wait must never outlive the callbacks: a part whose
/// task vanished without one, or a background wake whose drain never came, used to hold
/// the upload until the app was killed.
struct PartLedger: Sendable, Equatable {
  /// Parts signed and started per pass. Four server windows (1 GiB at 8 MiB parts) carry a
  /// whole room scan, so iOS can finish it with the app suspended or closed and no wake is
  /// needed to ask the API for the next window.
  static let stageLimit = 4 * UploadState.windowSize
  /// A part whose URL lapses within this margin is re-signed before it starts.
  static let refreshMargin: TimeInterval = 5 * 60
  /// A part with no task and no callback for this long will never report.
  static let lostAfter: TimeInterval = 2 * 60

  private(set) var outstanding: Set<Int> = []
  /// When each outstanding part was first seen missing from the session.
  private var missing: [Int: Date] = [:]
  /// Bumped on every change, so a snapshot taken across a suspension can be discarded.
  private(set) var revision = 0

  var idle: Bool { outstanding.isEmpty }
  func contains(_ part: Int) -> Bool { outstanding.contains(part) }

  mutating func submitted(_ part: Int) {
    outstanding.insert(part)
    missing[part] = nil
    revision += 1
  }

  mutating func sawProgress(_ part: Int) {
    // A byte callback proves the task survived the earlier snapshot.
    if missing.removeValue(forKey: part) != nil { revision += 1 }
  }

  mutating func finished(_ part: Int) {
    outstanding.remove(part)
    missing[part] = nil
    revision += 1
  }

  /// The session's own task list replaces the mirror before a new pass is planned.
  mutating func adopt(_ active: Set<Int>) {
    outstanding = active
    missing = [:]
    revision += 1
  }

  mutating func clear() { adopt([]) }

  /// Compare the mirror with the session. A daemon task can leave the session's task list
  /// shortly before its callback runs, so a first miss only starts the clock; a part still
  /// missing `lostAfter` later is dropped and will be signed and sent again. Tasks the
  /// mirror did not know about are waited for.
  mutating func reconcile(active: Set<Int>, now: Date) -> Set<Int> {
    var lost: Set<Int> = []
    for part in outstanding where !active.contains(part) {
      if let since = missing[part] {
        if now.timeIntervalSince(since) >= Self.lostAfter { lost.insert(part) }
      } else {
        missing[part] = now
      }
    }
    for part in active { missing[part] = nil }
    outstanding.subtract(lost)
    outstanding.formUnion(active)
    for part in lost { missing[part] = nil }
    revision += 1
    return lost
  }

  /// Running parts whose signed URL lapses before `refreshMargin` from now. Parts with no
  /// recorded expiry (signed by an older build) are left to fail and re-sign on their own.
  static func stale(_ active: Set<Int>, signedUntil: [Int: Date], now: Date) -> Set<Int> {
    active.filter { part in
      signedUntil[part].map { $0.timeIntervalSince(now) < refreshMargin } ?? false
    }
  }

  /// iOS calls the drain once a wake's events are delivered. A foreground pass stops
  /// waiting for one that is `lostAfter` overdue.
  static func overdue(since: Date, now: Date) -> Bool {
    now.timeIntervalSince(since) >= lostAfter
  }
}
