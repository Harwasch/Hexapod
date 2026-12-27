import Foundation

public enum ScanQuality: String, CaseIterable, Codable, Sendable {
  case fast, high, max
  public var price: String {
    switch self {
    case .fast: "Free"
    case .high: "~$1–4"
    case .max: "~$4–12"
    }
  }
}

public struct ScanBuild: Codable, Equatable, Sendable {
  public var quality: ScanQuality
  public var keepImproving: Bool
  public init(quality: ScanQuality = .fast, keepImproving: Bool = false) {
    self.quality = quality
    self.keepImproving = keepImproving
  }
}

/// No work on Stop. A durable decision can also arrive from the scene view.
public struct ScanFlow: Sendable {
  public enum Phase: Equatable, Sendable {
    case recording, choosing
    case submitting(ScanBuild)
    case observing(ScanBuild)
  }
  public private(set) var phase: Phase = .recording
  public init() {}
  public mutating func stop() {
    if phase == .recording { phase = .choosing }
  }
  public mutating func submit(_ build: ScanBuild) -> Bool {
    guard phase == .choosing else { return false }
    phase = .submitting(build)
    return true
  }
  public mutating func retry() {
    if case .submitting = phase { phase = .choosing }
  }
  public mutating func accept(_ build: ScanBuild) -> Bool {
    switch phase {
    case .recording, .observing: return false
    case .choosing, .submitting:
      phase = .observing(build)
      return true
    }
  }
}

/// Close the archive independently of preview. Parked phones idle after ten seconds.
public struct ObserveDial: Sendable {
  private var dial = Dial(.scan)
  private var parkedSince: UInt64?
  public init() {}
  public mutating func step(
    ms: UInt64, recording: Bool, moving: Bool, difference: Double, pin: Level?
  ) -> Level {
    if recording || moving { parkedSince = nil } else if parkedSince == nil { parkedSince = ms }
    let parked = parkedSince.map { ms >= $0 + 10_000 } ?? false
    let base: Level = recording ? .scan : (parked ? .idle : .watch)
    if dial.base == .scan && !recording { dial = Dial(.watch) }
    dial.setBase(base)
    dial.pin = pin
    return dial.step(ms: ms, difference: difference)
  }
}
