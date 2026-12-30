import Foundation
import Testing
@testable import DroneKit

let testIdentity = NeoIdentity(ble: UUID(uuidString: "11111111-1111-1111-1111-111111111111")!,
  link: UUID(uuidString: "22222222-2222-2222-2222-222222222222")!)
let sequenceID: UInt16 = 0x9234
let testStick = DUML.sticks(Sticks(right: 0.5, up: -0.25, forward: -1, turn: 1), sequenceID)

extension Array where Element == UInt8 {
  var hex: String { map { String(format: "%02x", $0) }.joined() }
}

@Test func pythonDUML() throws {
  let s = sequenceID
  #expect(testIdentity.identify(s).encode().hex == Golden.verify)
  #expect(testIdentity.report(s).encode().hex == Golden.link)
  #expect(testIdentity.report(s, wifi: true).encode().hex == Golden.wifi)
  #expect(testStick.encode().hex == Golden.stick)
  #expect(DUML.sticks(.neutral, s).encode().hex == Golden.neutral)
  #expect(DUML.action(.takeOff, s).encode().hex == Golden.takeOff)
  #expect(DUML.action(.land, s).encode().hex == Golden.land)
  #expect(DUML.action(.forceLand, s).encode().hex == Golden.forceLand)
  #expect(DUML.record(true, s).encode().hex == Golden.record)
  #expect(DUML.record(false, s).encode().hex == Golden.stop)
  #expect(try DUML.pitch(-Double.pi / 18, s).encode().hex == Golden.pitch)
  #expect(throws: DroneFailure.self) { try DUML.pitch(.nan, s) }
}

@Test func partialFramesAndChecksums() {
  let frame = testStick.encode()
  for i in frame.indices {
    var bad = frame
    bad[i] ^= 1
    #expect(DUML.decode(bad) == nil)
    var decoder = DUMLStream()
    #expect(decoder.ingest([0, 1] + frame.prefix(i)).isEmpty)
    #expect(decoder.ingest(Bytes(frame.dropFirst(i)) + frame) == [testStick, testStick])
  }
}

@Test func buttonApprovalIsRequiredAndCorrelated() throws {
  var p = Pairing(testIdentity)
  var reply = DUML(from: 7, to: 2, seq: 0, flags: 0xc0, set: 7, id: 0x45, body: [0, 1])
  #expect(try p.handle(reply).isEmpty)
  reply = DUML(from: 7, to: 2, seq: p.request.seq, flags: 0xc0, set: 7, id: 0x45, body: [0, 2])
  #expect(try p.handle(reply).isEmpty)
  #expect(p.needsButton)
  var push = DUML(from: 7, to: 2, seq: 0, set: 7, id: 0x46, body: [0])
  #expect(throws: DroneFailure.self) { try p.handle(push) }
  push.body = [1]
  #expect(try p.handle(push).map(\.id) == [0x46, 0x93, 12])
  #expect(!p.needsButton)
}
