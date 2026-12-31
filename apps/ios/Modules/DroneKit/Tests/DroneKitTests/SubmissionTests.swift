import Foundation
import Testing
@testable import DroneKit

private actor DelayedSocket: Neo2UDP {
  var pending: Neo2Submission?
  var count = 0
  func join(ssid: String, passphrase: String) {}
  func open(host: String, port: UInt16) -> AsyncStream<Data> { AsyncStream { $0.finish() } }
  func send(_ datagram: Data) { count += 1 }
  func send(_ datagram: Data, submission: Neo2Submission) async throws {
    pending = submission
    try? await Task.sleep(for: .seconds(1))
    try submission.submit { count += 1 }
  }
  func close() {}
}

@Test func stopRevokesDelayedTakeoffAndExpiredSticksAtSocket() async throws {
  let gate = SendGate()
  let now = ProcessInfo.processInfo.systemUptime
  let launch = gate.ticket(until: now + 1, moving: true)
  let socket = DelayedSocket()
  let task = Task { try await launch.send(Data([1]), via: socket) }
  while await socket.pending == nil { await Task.yield() }
  gate.revoke(stop: true)
  #expect(throws: DroneFailure.timedOut) { try launch.submit { Issue.record("late launch") } }
  let land = gate.ticket(until: now + 1)
  try land.submit {}
  #expect(throws: DroneFailure.timedOut) { try land.submit {} }
  gate.reset()
  let stick = gate.ticket(until: now + 0.05, moving: true)
  await #expect(throws: DroneFailure.timedOut) { try await stick.send(Data([2]), via: socket) }
  #expect(await socket.count == 0)
  task.cancel()
  _ = try? await task.value
}

@Test func occupiedShaftRevokesPendingOverrideAtEnqueue() {
  let permit = LandingPermit()
  let ticket = SendGate().ticket(until: ProcessInfo.processInfo.systemUptime + 1, permit: permit)
  permit.revoke()
  #expect(throws: DroneFailure.timedOut) { try ticket.submit { Issue.record("late override") } }
}
