import Testing
@testable import DroneKit

private func accept(_ wire: inout SWUDP) {
  _ = wire.receive(wire.envelope(0, [1, 3, 0, 0, 2, 0, 0]), now: 0)
}

private func fragment(_ wire: SWUDP, _ slot: UInt16, _ data: Bytes, _ word: UInt32 = 256,
  high: UInt16 = 5) -> Bytes
{
  var b: Bytes = []
  b.put(wire.anchor)
  b.put(wire.anchor &+ high * 8)
  b.put(UInt32(0))
  b.put(word)
  return wire.envelope(2, b + data, seq: wire.anchor &+ slot * 8)
}

@Test func udpVectorsAndReliableAck() {
  var wire = SWUDP(session: 0x4567, anchor: 0x2000)
  #expect(wire.syn.hex == Golden.syn)
  #expect(wire.qos(testStick.encode()).hex == Golden.qos)
  #expect(wire.reliable(testStick.encode())?.hex == Golden.reliable)
  #expect(wire.reliable([1]) == nil)
  accept(&wire)
  var ack = Bytes(repeating: 0, count: 26)
  ack[16] = 8
  ack[17] = 32
  _ = wire.receive(wire.envelope(1, ack), now: 1)
  #expect(wire.awaiting == nil)
  #expect(wire.reliable([1]) != nil)
  _ = wire.receive(wire.envelope(1, ack), now: 2)
  #expect(wire.awaiting != nil)
}

@Test func holesAreReportedAndReleasedInOrder() {
  for base: UInt16 in [0x2000, 0xffe8] {
    var wire = SWUDP(session: 0x4567, anchor: base)
    accept(&wire)
    var arrivals: [Delivery] = []
    for s: UInt16 in [5, 2, 2, 3, 4, 1] {
      if case .video(let blocks) = wire.receive(fragment(wire, s, [UInt8(s)]), now: Double(s)) {
        arrivals += blocks
      }
      if base == 0x2000 && s == 2 { #expect(wire.qos().hex == Golden.holes) }
    }
    #expect(arrivals.flatMap(\.bytes) == [1, 2, 3, 4, 5])
    #expect(arrivals.map(\.arrival) == [1, 2, 3, 4, 5])
  }
}

@Test func doubleErasureAndTail() {
  let a = Bytes(10...17), b = Bytes(126...133), c = Bytes(242...249)
  let parity = zip(zip(a, b), c).map { ($0.0.0 ^ $0.0.1) ^ $0.1 }
  let q: Bytes = [0x30, 0x3a, 0x5f, 0xd9, 0xdc, 0xd7, 0x7a, 0xfd]
  #expect(q.hex == Golden.parity)
  #expect(Erasure.repair(3, [0: a, 1: b, 4: q]) == [2: c])
  var wire = SWUDP()
  accept(&wire)
  var output: Bytes = []
  for (i, data) in [(4, q), (1, b), (3, parity)] {
    let word = UInt32(0x4301 | (i << 15) | (5 << 21))
    if case .video(let blocks) = wire.receive(fragment(wire, UInt16(i + 1), data, word), now: 1) {
      output += blocks.flatMap(\.bytes)
    }
  }
  let expected = a + b + Bytes(c.prefix(5))
  #expect(output == expected)
}
