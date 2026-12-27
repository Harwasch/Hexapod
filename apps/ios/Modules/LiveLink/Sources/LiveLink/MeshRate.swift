import Foundation

/// One message per pose at most. A publish completes when the SDK accepts
/// it. A worker state upsert separately confirms a persisted full mesh.
public struct MeshRate: Sendable {
  public let enabled: Bool
  private var hz = 10
  private var outstanding = 0
  private var congested = false
  private var saved: UInt64?
  private var viewer: UInt64?

  public init(enabled: Bool = false) { self.enabled = enabled }

  public mutating func viewerPing(at ms: UInt64) { viewer = ms }

  /// Only pass authenticated worker state. Compare phone times throughout.
  public mutating func workerState(_ data: Data, sensor: String) {
    struct State: Decodable {
      struct Element: Decodable {
        let id: String
        let deviceMs: UInt64
      }
      let op: String
      let element: Element
    }
    guard let state = try? JSONDecoder().decode(State.self, from: data),
      state.op == "upsert", state.element.id.hasPrefix("mesh:\(sensor):") else { return }
    saved = max(saved ?? 0, state.element.deviceMs)
  }

  public mutating func beginReliable() {
    congested = outstanding > 0
    outstanding += 1
  }

  public mutating func finishReliable(elapsed: Duration, mesh: Bool, succeeded: Bool = true) {
    outstanding -= 1
    // Reserve at least three quarters of a 30 Hz pose interval for other work.
    if !succeeded || congested || elapsed >= .milliseconds(8) {
      hz = 10
    } else if mesh && enabled {
      hz = min(30, hz + 1)
    }
  }

  /// Sample on the pose tick, before advancing MeshSchedule. Never accumulate
  /// credit. Allow two viewer heartbeats and a 400 ms write plus a round trip.
  public mutating func admission(at ms: UInt64) -> Int {
    guard enabled else { return 10 }
    guard outstanding == 0 else {
      congested = true
      hz = 10
      return 0
    }
    guard let saved, saved <= ms, ms - saved <= 1000,
      let viewer, viewer <= ms, ms - viewer <= 2000 else {
      hz = 10
      return hz
    }
    return hz
  }
}
