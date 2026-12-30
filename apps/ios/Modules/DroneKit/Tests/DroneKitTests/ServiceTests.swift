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
