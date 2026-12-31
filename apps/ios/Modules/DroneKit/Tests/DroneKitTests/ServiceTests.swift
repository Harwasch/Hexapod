import Foundation
import Testing
@testable import DroneKit

@Test func referenceServiceMessages() {
  let modes: Bytes = [4, 4, 4, 0, 0]
  let presence = testIdentity.presence(nonce: 10, counter: 7, modes: modes)
  #expect(testIdentity.forward(presence, sequence: 1).encode().hex == Golden.presence)
  #expect(testIdentity.forward(testIdentity.query(sequenceID), sequence: 1).encode().hex == Golden.query)
  #expect(testIdentity.forward(testStick, sequence: 54321).encode().hex == Golden.forward)
  #expect(DUML.serviceRequest(sequenceID, modes: modes).encode().hex == Golden.serviceRequest)
  #expect(DUML.heartbeat(sequenceID).encode().hex == Golden.heartbeat)
}

@Test func unsolicitedCompletionCannotBindPeer() {
  var service = Service(identity: testIdentity)
  let fake = DUML(from: 0xe9, to: 0xee, seq: 4, set: 0x51, id: 6, body: Bytes(repeating: 0, count: 51))
  let (_, inner) = service.handle(fake, now: 0)
  #expect(inner == nil)
  #expect(!service.ready(0))
}

@Test func seiDoesNotSplitPictures() {
  let prefix: Bytes = [0, 0, 0, 1]
  func nal(_ type: UInt8, _ count: Int) -> Bytes {
    prefix + [type * 2, 1, 128] + Bytes(repeating: 42, count: count)
  }
  let headers = nal(32, 20) + nal(33, 24) + nal(34, 5)
  for metadata: Bytes in [[0, 0, 1, 64, 1, 128], [0, 0, 3, 1, 64, 1, 128, 128]] {
    let sei = prefix + [78, 1, 5, 6] + metadata
    let picture = headers + sei + nal(19, 33)
    let stream = picture + nal(1, 12) + nal(1, 2)
    var parser = HEVC()
    let units = stream.flatMap { parser.ingest([$0], arrival: 1) }
    #expect(units.count == 2)
    #expect(units.first?.keyframe == true)
    #expect(units.last?.keyframe == false)
    #expect(units.first.map { Bytes($0.annexB) } == picture)
  }
}

@Test func bindingRejectsWrongRoutesAndReboots() {
  var service = Service(identity: testIdentity)
  func beacon(nonce: UInt16, destination: UInt32) -> DUML {
    var bytes = Bytes(repeating: 0, count: 55)
    bytes[0] = 5
    bytes[3] = 36
    bytes.replaceSubrange(4..<23, with: testIdentity.serial)
    bytes[24] = 4
    bytes[51] = 64
    bytes[52] = 2
    bytes[49] = UInt8(truncatingIfNeeded: nonce)
    bytes[50] = UInt8(nonce >> 8)
    let message = DUML(from: 233, to: 238, seq: 0, flags: 0, set: 81, id: 19, body: bytes)
    let carrier = testIdentity.forward(message, sequence: 1, to: destination)
    return DUML(from: 39, to: 238, seq: 1, flags: 0, set: 81, id: 1, body: carrier.body)
  }
  _ = service.handle(beacon(nonce: 1, destination: 0), now: 1)
  _ = service.handle(beacon(nonce: 2, destination: .max), now: 2)
  #expect(!service.failed)
  #expect(!service.ready(2))
  _ = service.handle(beacon(nonce: 3, destination: .max), now: 3)
  #expect(service.failed)
  #expect(service.tick(4).isEmpty)
}

@Test func oneOwnerAndPinnedRouteOnly() {
  let lease = RadioOwner()
  let first = UUID(), second = UUID()
  #expect(lease.acquire(first))
  lease.release(second)
  #expect(!lease.acquire(second))
  lease.release(first)
  #expect(lease.acquire(second))
  var service = Service(identity: testIdentity, expectedPeer: [0, 0, 36] + Bytes(repeating: 1, count: 20))
  var b = Bytes(repeating: 0, count: 55)
  b[0] = 5
  b[3] = 36
  b.replaceSubrange(4..<23, with: testIdentity.serial)
  b[24] = 4
  b[49] = 1
  b[51] = 64
  b[52] = 2
  let message = DUML(from: 233, to: 238, seq: 0, flags: 0, set: 81, id: 19, body: b)
  let body = testIdentity.forward(message, sequence: 1).body
  _ = service.handle(DUML(from: 39, to: 238, seq: 1, flags: 0, set: 81, id: 1, body: body), now: 1)
  #expect(service.failed && service.peer.isEmpty)
}

@Test func unresolvedFlightSurvivesRestartAndCorruptionFailsClosed() throws {
  let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: file) }
  let original = RecoveryJournal(file: file)
  #expect(try original.pending() == nil)
  let aircraft: Bytes = [0, 0, 36] + Bytes(repeating: 42, count: 20)
  try original.mark(aircraft)
  let restarted = RecoveryJournal(file: file)
  #expect(try restarted.pending() == aircraft)
  try Data([0]).write(to: file)
  #expect(throws: DroneFailure.self) { try restarted.pending() }
  try restarted.clear()
  #expect(try original.pending() == nil)
}
