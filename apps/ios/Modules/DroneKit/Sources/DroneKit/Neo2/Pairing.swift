import Foundation

struct SequenceNumbers {
  var current = UInt16.random(in: 0x8000...0xfffe)
  mutating func next() -> UInt16 {
    current = current >= 0xfffe ? 0x8000 : current + 1
    return current
  }
}

/// BLE transactions are serialized. A button result is a push, independent of the request sequence.
/// Never interpolate peer bytes into errors. Credentials live only through the hotspot join.
struct Pairing {
  private let identity: NeoIdentity
  private var numbers = SequenceNumbers()
  private(set) var request: DUML
  private(set) var ssid: String?
  private(set) var passphrase: String?
  private(set) var needsButton = false
  private var granted = false
  private var identified = false

  init(_ identity: NeoIdentity) {
    self.identity = identity
    request = identity.identify(numbers.next())
  }

  private mutating func read(_ id: UInt8) -> DUML {
    request = DUML(to: 7, seq: numbers.next(), set: 7, id: id)
    return request
  }

  mutating func handle(_ packet: DUML) throws -> [DUML] {
    guard packet.from == 7, packet.to == 2, packet.set == 7 else { return [] }
    let b = packet.body
    let invalid = DroneFailure.refused("Pairing")
    var output: [DUML] = []
    if packet.id == 0x46 {
      guard b.first == 1 else { throw invalid }
      output.append(DUML(to: 7, seq: packet.seq, flags: 0xc0, set: 7, id: 0x46, body: [0]))
      guard request.id == 0x45 else { return output }
      granted = true
    } else {
      guard packet.replies(to: request), packet.flags == 0xc0 else { return [] }
      guard b.first == 0 else { throw invalid }
      switch packet.id {
      case 0x45:
        guard !identified, b == [0, 1] || b == [0, 2] else { throw invalid }
        identified = true
        granted = granted || b == [0, 1]
      case 12:
        guard b.count == 7 else { throw invalid }
        return [read(7)]
      case 7, 14:
        guard b.count >= 3, Int(b[1]) == b.count - 2, !b.dropFirst(2).contains(0),
          let value = String(bytes: b.dropFirst(2), encoding: .utf8) else { throw invalid }
        if packet.id == 7 {
          guard b[1] <= 32 else { throw invalid }
          ssid = value
          return [read(14)]
        }
        guard (8...63).contains(b[1]) else { throw invalid }
        passphrase = value
        return []
      default: return []
      }
    }
    needsButton = identified && !granted
    if identified && granted {
      output.append(identity.report(numbers.next()))
      output.append(read(12))
    }
    return output
  }
}
