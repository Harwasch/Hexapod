import Foundation

/// One reader per connection. Only routine samples may replace one another.
/// The radio callbacks never wait for a slow decoder or a suspended UI.
package final class DroneEventBuffer: @unchecked Sendable {
  private let lock = NSLock()
  private var transitions: [DroneEvent] = []
  private var head = 0
  private var state: Telemetry?
  private var routine: Telemetry?
  private var picture: VideoUnit?
  private var newestIsPicture = false
  private var waiter: CheckedContinuation<DroneEvent?, Never>?
  private var finished = false

  package init() {}

  package var stream: AsyncStream<DroneEvent> {
    AsyncStream(unfolding: { await self.next() }, onCancel: { self.finish() })
  }

  package func yield(_ event: DroneEvent) {
    lock.withLock {
      guard !finished else { return }
      switch event {
      case .link:
        state = nil
        routine = nil
        picture = nil
        transitions.append(event)
      case .telemetry(let t):
        if let state, state.sameSafetyState(as: t) {
          routine = t
          newestIsPicture = false
        } else {
          // Earlier routine data must never appear after a newer state change.
          routine = nil
          picture = nil
          transitions.append(event)
        }
        state = t
      case .video(let frame):
        picture = frame
        newestIsPicture = true
      }
      if let waiter {
        self.waiter = nil
        waiter.resume(returning: pop())
      }
    }
  }

  package func finish() {
    lock.withLock {
      finished = true
      waiter?.resume(returning: nil)
      waiter = nil
    }
  }

  private func next() async -> DroneEvent? {
    await withCheckedContinuation { continuation in
      lock.withLock {
        if let event = pop() { continuation.resume(returning: event) }
        else if finished || waiter != nil { continuation.resume(returning: nil) }
        else { waiter = continuation }
      }
    }
  }

  private func pop() -> DroneEvent? {
    if head < transitions.count {
      let event = transitions[head]
      head += 1
      if head == transitions.count || (head >= 64 && head >= transitions.count / 2) {
        transitions.removeFirst(head)
        head = 0
      }
      return event
    }
    if let routine, newestIsPicture || picture == nil {
      self.routine = nil
      return .telemetry(routine)
    }
    if let picture {
      self.picture = nil
      return .video(picture)
    }
    return nil
  }
}

private extension Telemetry {
  func sameSafetyState(as t: Telemetry) -> Bool {
    flight == t.flight && motorsOn == t.motorsOn && batteryCritical == t.batteryCritical
      && landingDemanded == t.landingDemanded && landingReason == t.landingReason
      && (confirmationRequestedAt == nil) == (t.confirmationRequestedAt == nil)
      && (height?.isFinite == true) == (t.height?.isFinite == true)
      && (attitude?.y.isFinite == true) == (t.attitude?.y.isFinite == true)
      && stationary == t.stationary
      && recording == t.recording && powerState == t.powerState && groundEvidence == t.groundEvidence
  }

  // Missing motion, movement and stationary evidence have different effects
  // on the landing override. Preserve every transition between them.
  var stationary: Bool? {
    guard let velocity else { return nil }
    let speed2 = (velocity * velocity).sum()
    return speed2.isFinite ? speed2 <= 0.03 * 0.03 : nil
  }

  var powerState: Int {
    guard let batteryPercent, (0...100).contains(batteryPercent) else { return -1 }
    return Int(batteryPercent)
  }

  var groundEvidence: Bool {
    guard flight == .grounded, motorsOn == false, let velocity else { return false }
    return abs(height ?? .infinity) <= 0.1 && (velocity * velocity).sum() <= 0.01
  }
}
