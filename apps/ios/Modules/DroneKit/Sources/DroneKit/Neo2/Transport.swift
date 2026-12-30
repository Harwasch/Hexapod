import Foundation

/// D supplies the platform transports. Open returns a fresh stream, finished on link loss.
/// Discover FFF0, subscribe to FFF4 before returning. Write one complete DUML message to FFF5
/// without response, splitting to the negotiated MTU in order. Never log payloads or credentials.
public protocol Neo2BLE: Sendable {
  func open() async throws -> AsyncStream<Data>
  func write(_ message: Data) async throws
  func close() async
}

/// Join only once. Connect a Wi-Fi-bound socket to the supplied peer, filtering other senders.
/// Deliver one datagram per element with a bounded queue. Close must also finish the stream.
public protocol Neo2UDP: Sendable {
  func join(ssid: String, passphrase: String) async throws
  func open(host: String, port: UInt16) async throws -> AsyncStream<Data>
  func send(_ datagram: Data) async throws
  /// Call submission.submit around the synchronous socket enqueue, after all suspension points.
  func send(_ datagram: Data, submission: Neo2Submission) async throws
  func close() async
}

public extension Neo2UDP {
  // Old transports cannot safely submit flight packets.
  func send(_ datagram: Data, submission: Neo2Submission) async throws {
    throw DroneFailure.unsupported
  }
}

/// The same lock linearizes Stop, generation changes and actual socket submission.
final class SendGate: @unchecked Sendable {
  fileprivate let lock = NSLock()
  fileprivate var epoch: UInt64 = 0
  fileprivate var motion: UInt64 = 0
  fileprivate var stopped = false

  func reset() { lock.withLock { epoch &+= 1; stopped = false } }
  func revoke(stop: Bool) {
    lock.withLock { motion &+= 1; stopped = stopped || stop }
  }
  func ticket(until deadline: Double, moving: Bool = false, permit: LandingPermit? = nil) -> Neo2Submission {
    lock.withLock { Neo2Submission(self, epoch, moving ? motion : nil, deadline, permit) }
  }
}

public final class Neo2Submission: @unchecked Sendable {
  private let gate: SendGate
  private let epoch: UInt64
  private let motion: UInt64?
  private let deadline: Double
  private var consumed = false
  private let permit: LandingPermit?

  fileprivate init(_ gate: SendGate, _ epoch: UInt64, _ motion: UInt64?, _ deadline: Double,
    _ permit: LandingPermit?)
  {
    self.permit = permit
    self.gate = gate
    self.epoch = epoch
    self.motion = motion
    self.deadline = deadline
  }

  /// Only enqueue here. Do not block or wait for a completion callback inside this closure.
  public func submit(_ enqueue: () throws -> Void) throws {
    try gate.lock.withLock {
      guard !consumed, epoch == gate.epoch,
        motion == nil || (!gate.stopped && gate.motion == motion),
        ProcessInfo.processInfo.systemUptime < deadline else { throw DroneFailure.timedOut }
      consumed = true
      if let permit { try permit.use(enqueue) } else { try enqueue() }
    }
  }

  func send(_ data: Data, via transport: any Neo2UDP) async throws {
    // Never join an uncooperative suspended transport on the watchdog's critical path.
    let (results, output) = AsyncThrowingStream<Void, Error>.makeStream()
    let sender = Task {
      do {
        try await transport.send(data, submission: self)
        output.yield(())
        output.finish()
      } catch { output.finish(throwing: error) }
    }
    let timeout = Task {
      try await Task.sleep(for: .seconds(max(0, deadline - ProcessInfo.processInfo.systemUptime)))
      output.finish(throwing: DroneFailure.timedOut)
    }
    defer {
      gate.lock.withLock { consumed = true }
      sender.cancel()
      timeout.cancel()
    }
    for try await _ in results { return }
    throw DroneFailure.notConnected
  }
}

protocol MotionRevoking: Sendable {
  func revokeMotion()
}
