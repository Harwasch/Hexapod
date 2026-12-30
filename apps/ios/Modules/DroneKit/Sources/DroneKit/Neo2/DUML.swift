import Foundation

// Bounded, zero-based arrays at wire boundaries. Only call word/dword on a checked record.
typealias Bytes = [UInt8]

extension Array where Element == UInt8 {
  func word(_ i: Int) -> UInt16 { UInt16(self[i]) | UInt16(self[i + 1]) << 8 }
  func signed(_ i: Int) -> Double { Double(Int16(bitPattern: word(i))) }
  func dword(_ i: Int) -> UInt32 { UInt32(word(i)) | UInt32(word(i + 2)) << 16 }

  mutating func put<T: FixedWidthInteger>(_ value: T) {
    Swift.withUnsafeBytes(of: value.littleEndian) { append(contentsOf: $0) }
  }

  private func crc(_ initial: UInt16, _ polynomial: UInt16, _ count: Int) -> UInt16 {
    var value = initial
    for byte in prefix(count) {
      value ^= UInt16(byte)
      for _ in 0..<8 { value = value >> 1 ^ (value & 1 == 0 ? 0 : polynomial) }
    }
    return value
  }

  var headerCRC: UInt8 { UInt8(crc(0x77, 0x8c, 3)) }
  func frameCRC(_ n: Int) -> UInt16 { crc(0x3692, 0x8408, n) }
}

struct DUML: Sendable, Equatable {
  var from: UInt8 = 2
  let to: UInt8
  let seq: UInt16
  var flags: UInt8 = 0x40
  let set: UInt8
  let id: UInt8
  var body: Bytes = []

  func encode() -> Bytes {
    guard body.count <= 1010 else { return [] }
    var b: Bytes = [0x55]
    b.put(UInt16(0x400 + 13 + body.count))
    b += [b.headerCRC, from, to]
    b.put(seq)
    b += [flags, set, id] + body
    b.put(b.frameCRC(b.count))
    return b
  }

  static func decode(_ b: Bytes) -> DUML? {
    guard (13...1023).contains(b.count), b[0] == 0x55, b.word(1) == 0x400 + b.count,
      b[3] == b.headerCRC, b.word(b.count - 2) == b.frameCRC(b.count - 2) else { return nil }
    return DUML(from: b[4], to: b[5], seq: b.word(6), flags: b[8], set: b[9],
      id: b[10], body: Array(b[11..<(b.count - 2)]))
  }

  func replies(to request: DUML) -> Bool {
    from == request.to && to == request.from && seq == request.seq && set == request.set
      && id == request.id && (flags == 0xc0 || flags == 0x80)
  }

  enum Action: UInt8 { case takeOff = 1, land = 2, confirmLanding = 0x1e, forceLand = 0x1f }
  static func action(_ action: Action, _ seq: UInt16) -> DUML {
    DUML(to: 3, seq: seq, set: 3, id: 0x2a, body: [action.rawValue])
  }

  static func sticks(_ s: Sticks, _ seq: UInt16) -> DUML {
    var word: UInt64 = 1 << 62
    for (index, value) in [s.right, s.forward, s.up, s.turn].enumerated() {
      let normalized = value.isFinite ? max(-1, min(1, value)) : 0
      let channel = (normalized * (index == 2 ? 400 : 600)).rounded(.towardZero)
      word |= UInt64(channel / 1000 * 660 + 1024) << (8 + 11 * index)
    }
    var body: Bytes = [1, 13]
    body.put(word)
    body += [0, 2, 0, 0, 6, 0x55, 1, 4]
    return DUML(to: 0xa9, seq: seq, flags: 0, set: 1, id: 10, body: body)
  }

  static func pitch(_ radians: Double, _ seq: UInt16) throws -> DUML {
    guard (-Double.pi / 6...0).contains(radians) else { throw DroneFailure.refused("Pitch") }
    var body = Bytes(repeating: 0, count: 4)
    body.put(Int16(radians * 180 / .pi * 10))
    return DUML(to: 4, seq: seq, set: 4, id: 0x14, body: body + [7, 10])
  }

  static func record(_ on: Bool, _ seq: UInt16) -> DUML {
    DUML(to: 1, seq: seq, set: 2, id: 2, body: [on ? 1 : 0])
  }
}

struct DUMLStream {
  private var pending: Bytes = []

  mutating func ingest(_ bytes: Bytes) -> [DUML] {
    guard bytes.count <= 100_000 else { pending = []; return [] }
    pending += bytes
    var packets: [DUML] = []
    var i = 0
    while pending.count - i >= 4 {
      let length = Int(pending.word(i + 1)) - 0x400
      guard pending[i] == 0x55, (13...1023).contains(length),
        Bytes(pending[i..<(i + 3)]).headerCRC == pending[i + 3] else { i += 1; continue }
      if pending.count - i < length { break }
      if let packet = DUML.decode(Array(pending[i..<(i + length)])) {
        packets.append(packet)
        i += length
      } else { i += 1 }
    }
    pending.removeFirst(i)
    return packets
  }
}

struct NeoIdentity: Sendable {
  let ble: String
  let serial: Bytes

  init(ble: UUID = UUID(), link: UUID = UUID()) {
    self.ble = ble.uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    serial = Array(link.uuidString.replacingOccurrences(of: "-", with: "").lowercased().utf8.prefix(19))
  }

  var hash: UInt32 {
    var value: UInt64 = 0
    for byte in serial + [95, 48] { value = (value * 256 + UInt64(byte)) % 0xffff_fffb }
    return UInt32(value)
  }

  func report(_ seq: UInt16, wifi: Bool = false) -> DUML {
    var b: Bytes = [1]
    b.put(UInt16(9003))
    b += wifi ? [4, 0, 0, 0] : [0]
    b += serial + Bytes(repeating: 0, count: wifi ? 5 : 1)
    return DUML(to: wifi ? 0x1b : 7, seq: seq, set: 7, id: 0x93, body: b)
  }

  func identify(_ seq: UInt16) -> DUML {
    let body = [32] + Bytes(ble.utf8) + [7] + Bytes("DJI Fly".utf8)
    return DUML(to: 7, seq: seq, set: 7, id: 0x45, body: body)
  }
}
