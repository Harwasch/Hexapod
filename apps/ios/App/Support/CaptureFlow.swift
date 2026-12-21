import Foundation

/// The UI cannot return to idle until the accepted writes have drained and a manifest exists.
enum CapturePhase: Equatable, Sendable {
  case idle, starting
  case recording(Date), paused(Date)
  case stopping
  case saved(URL)
  case failed
  // Only called by the archive owner. Camera readiness can time out before
  // any writer exists. A new attempt should still be possible immediately.
  static func recorderFailure(_ error: any Error) -> Self {
    error is ScanReadiness ? .idle : .failed
  }
  var preservesSession: Bool {
    switch self {
    case .recording, .paused: true
    default: false
    }
  }
  var archiveFailed: Bool { self == .failed }
  var isPaused: Bool {
    if case .paused = self { return true }
    return false
  }

  // Keep the original timestamp. ARFrame timestamps and movie PTS include
  // the gap. A late session callback cannot restart a stopped recording.
  mutating func setInterrupted(_ paused: Bool) {
    switch (self, paused) {
    case (.recording(let start), true): self = .paused(start)
    case (.paused(let start), false): self = .recording(start)
    default: break
    }
  }

  var isBusy: Bool {
    switch self {
    case .starting, .recording, .paused, .stopping: true
    default: false
    }
  }
  func elapsed(at date: Date) -> TimeInterval {
    switch self {
    case .recording(let start), .paused(let start): max(0, date.timeIntervalSince(start))
    default: 0
    }
  }
  static func time(_ seconds: TimeInterval) -> String {
    guard seconds.isFinite, seconds <= Double(Int32.max) else { return "—" }
    let value = Int(max(0, seconds))
    return String(format: "%02d:%02d", value / 60, value % 60)
  }
}
