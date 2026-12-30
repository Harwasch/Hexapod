import DroneKit
import Foundation
import Synchronization

/// What the phone needs from NWConnection. Handing over is synchronous; `done` comes later.
protocol DatagramSocket: Sendable {
  func enqueue(_ data: Data, done: @escaping @Sendable ((any Error)?) -> Void)
  /// Throws away whatever has not left yet.
  func discard()
}

/// NWConnection keeps packets it cannot send and releases them when the path comes back, long
/// after the decision behind them expired. So nothing is handed over unless the socket can send
/// now, nothing joins a stuck queue, and dropping the link discards the queue.
final class DatagramLink: Sendable {
  private struct State {
    var socket: (any DatagramSocket)?
    var id: UInt64 = 0
    var ready = false
    var number: UInt64 = 0
    var sent: [UInt64: (at: Double, waiter: CheckedContinuation<Void, any Error>)] = [:]
  }
  /// The same age at which a stick value dies.
  private static let patience = 0.25
  private let state = Mutex(State())
  private let clock: @Sendable () -> Double
  init(clock: @escaping @Sendable () -> Double = { ProcessInfo.processInfo.systemUptime }) {
    self.clock = clock
  }

  func attach(_ socket: any DatagramSocket) -> UInt64 {
    drop()
    return state.withLock {
      $0.id += 1
      $0.socket = socket
      return $0.id
    }
  }

  /// Returns whether it could send before.
  @discardableResult func ready(_ id: UInt64, _ value: Bool) -> Bool {
    state.withLock { state in
      guard state.id == id, state.socket != nil else { return false }
      defer { state.ready = value }
      return state.ready
    }
  }

  /// Without an id, whichever socket is current.
  func drop(_ id: UInt64? = nil) {
    let old = state.withLock { state -> State? in
      guard id == nil || id == state.id else { return nil }
      let old = state
      state.socket = nil
      state.ready = false
      state.sent = [:]
      return old
    }
    old?.socket?.discard()
    for item in (old?.sent ?? [:]).values {
      item.waiter.resume(throwing: DroneFailure.notConnected)
    }
  }

  /// The permission is spent at the hand-over itself, after every point where this could have waited.
  func send(_ data: Data, submission: Neo2Submission? = nil) async throws {
    guard (1...65507).contains(data.count) else { throw DroneFailure.unsupported }
    try await withCheckedThrowingContinuation { waiter in
      do {
        if let submission {
          try submission.submit { try enqueue(data, waiter) }
        } else {
          try enqueue(data, waiter)
        }
      } catch { waiter.resume(throwing: error) }
    }
  }

  private func enqueue(_ data: Data, _ waiter: CheckedContinuation<Void, any Error>) throws {
    let now = clock()
    let (socket, number) = try state.withLock { state -> (any DatagramSocket, UInt64) in
      guard let socket = state.socket, state.ready else { throw DroneFailure.notConnected }
      guard state.sent.values.allSatisfy({ now - $0.at <= Self.patience }) else {
        throw DroneFailure.timedOut
      }
      state.number += 1
      state.sent[state.number] = (now, waiter)
      return (socket, state.number)
    }
    socket.enqueue(data) { [self] error in
      let item = state.withLock { $0.sent.removeValue(forKey: number) }
      if let error { item?.waiter.resume(throwing: error) } else { item?.waiter.resume() }
    }
  }
}
