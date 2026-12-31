import Foundation
import Synchronization
import Testing

@testable import DroneKit
@testable import DroneSupport

private final class FakeSocket: DatagramSocket {
  let sent = Mutex([Data]())
  let waiting = Mutex([@Sendable ((any Error)?) -> Void]())
  let discarded = Mutex(false)
  let stuck: Bool
  init(stuck: Bool = false) { self.stuck = stuck }
  func enqueue(_ data: Data, done: @escaping @Sendable ((any Error)?) -> Void) {
    sent.withLock { $0.append(data) }
    if stuck { waiting.withLock { $0.append(done) } } else { done(nil) }
  }
  func discard() { discarded.withLock { $0 = true } }
}

/// The phone's send, held up on its way to the socket.
private actor SlowPhone: Neo2UDP {
  let link: DatagramLink
  private var held: CheckedContinuation<Void, Never>?
  private(set) var holding = false
  init(_ link: DatagramLink) { self.link = link }
  func join(ssid: String, passphrase: String) {}
  func open(host: String, port: UInt16) -> AsyncStream<Data> { AsyncStream { $0.finish() } }
  func send(_ datagram: Data) async throws { try await link.send(datagram) }
  func send(_ datagram: Data, submission: Neo2Submission) async throws {
    if !holding {
      holding = true
      await withCheckedContinuation { held = $0 }
    }
    try await link.send(datagram, submission: submission)
  }
  func close() {}
  func release() {
    held?.resume()
    held = nil
  }
}

private func until(_ check: () async -> Bool) async throws {
  for _ in 0..<400 {
    if await check() { return }
    try await Task.sleep(for: .milliseconds(5))
  }
  Issue.record("Timed out")
}

@Test func stopDuringSuspendedSend() async throws {
  let socket = FakeSocket()
  let link = DatagramLink()
  link.ready(link.attach(socket), true)
  let phone = SlowPhone(link)
  let gate = SendGate()
  let now = ProcessInfo.processInfo.systemUptime
  let launch = gate.ticket(until: now + 30, moving: true)
  let sending = Task { try await phone.send(Data([1]), submission: launch) }
  try await until { await phone.holding }
  gate.revoke(stop: true)
  try await phone.send(Data([2]), submission: gate.ticket(until: now + 30))
  await phone.release()
  await #expect(throws: DroneFailure.timedOut) { try await sending.value }
  await #expect(throws: DroneFailure.timedOut) {
    try await link.send(Data([3]), submission: gate.ticket(until: now - 1))
  }
  #expect(socket.sent.withLock { $0 } == [Data([2])])
}

@Test func socketNeverKeepsOldPackets() async throws {
  let time = Mutex(1.0)
  let link = DatagramLink(clock: { time.withLock { $0 } })
  let early = FakeSocket()
  _ = link.attach(early)
  await #expect(throws: DroneFailure.notConnected) { try await link.send(Data([1])) }
  #expect(early.sent.withLock { $0.isEmpty })
  let socket = FakeSocket(stuck: true)
  let id = link.attach(socket)
  link.ready(id, true)
  let first = Task { try await link.send(Data([2])) }
  try await until { socket.sent.withLock { $0.count } == 1 }
  time.withLock { $0 = 1.3 }
  await #expect(throws: DroneFailure.timedOut) { try await link.send(Data([3])) }
  link.drop(id + 1)
  #expect(!socket.discarded.withLock { $0 })
  link.drop(id)
  await #expect(throws: DroneFailure.notConnected) { try await first.value }
  #expect(socket.discarded.withLock { $0 })
  for done in socket.waiting.withLock({ $0 }) { done(nil) }
  let fresh = FakeSocket()
  let next = link.attach(fresh)
  link.ready(id, true)
  await #expect(throws: DroneFailure.notConnected) { try await link.send(Data([4])) }
  link.ready(next, true)
  try await link.send(Data([5]))
  #expect(fresh.sent.withLock { $0 } == [Data([5])])
  #expect(socket.sent.withLock { $0 } == [Data([2])])
}
