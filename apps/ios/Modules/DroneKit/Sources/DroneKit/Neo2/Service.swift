// Wireless Link Manager v5. Service selection is bilateral. A beacon, a capability response,
// or an ACK alone cannot open a control route.
extension NeoIdentity {
  var device: Bytes { [4, 2, 0] + serial + [0] }

  func forward(_ packet: DUML, sequence: UInt32, to destination: UInt32 = .max) -> DUML {
    var b = packet.encode()
    b.put(hash)
    b.append(2)
    b.put(sequence)
    b.put(destination)
    b += [1, 0x82, 0, 0, 0, 0, 0, 0, 0]
    return DUML(from: 0x3b, to: 0xe9, seq: UInt16(truncatingIfNeeded: sequence),
      flags: 0, set: 0x51, id: 1, body: b)
  }

  func presence(nonce: UInt16, counter: UInt32, modes: Bytes) -> DUML {
    var b: Bytes = [5] + device
    b += modes.prefix(3)
    b += [0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 1]
    b.put(counter)
    b += [0, 0, 0, 0, 0, 0]
    b.put(nonce)
    b += [4] + modes.suffix(2) + [0]
    return .service(0x13, 0, b, flags: 0)
  }

  func query(_ seq: UInt16) -> DUML {
    var b: Bytes = [32, 1, 0]
    b.put(hash)
    return .service(0x41, seq, b + [4, 0, 6, 0, 10, 0])
  }
}

extension DUML {
  static func service(_ id: UInt8, _ seq: UInt16, _ body: Bytes, flags: UInt8 = 0x40) -> DUML {
    DUML(from: 0xee, to: 0xe9, seq: seq, flags: flags, set: 0x51, id: id, body: body)
  }

  static func serviceRequest(_ seq: UInt16, modes: Bytes) -> DUML {
    .service(2, seq, [5, 4, 4, 0, 0, 0, 2, 0, 2] + modes.suffix(2))
  }

  static func heartbeat(_ seq: UInt16) -> DUML {
    DUML(to: 0x28, seq: seq, flags: 0, set: 0, id: 0, body: [0, 2, 1, 0])
  }
}

struct Service {
  let identity: NeoIdentity
  private let nonce = UInt16.random(in: 1...65535)
  private var forwarding: UInt32 = 1
  private var numbers = SequenceNumbers()
  private let expectedPeer: Bytes?
  private(set) var peer: Bytes = []
  private var peerHash: UInt32 = 0
  private var generation: UInt16?
  private var seen = -Double.infinity
  private var peerReady = false
  private var counter: UInt32 = 0
  private var announce = -Double.infinity
  private var heartbeat = -Double.infinity
  private var report = -Double.infinity
  private var modes: Bytes = [4, 4, 4, 0, 0]
  private let target: Bytes = [5, 4, 4, 2, 1]
  private var query: UInt16?
  private var tries = 0
  private var next = -Double.infinity
  private var requested: DUML?
  private var completion: DUML?
  private var completionAck = false
  private var peerCompleted = false
  private var receivedDevice = false
  private(set) var failed = false

  init(identity: NeoIdentity, expectedPeer: Bytes? = nil) {
    self.identity = identity
    self.expectedPeer = expectedPeer
  }

  var committed: Bool { completionAck && peerCompleted && modes == target && !failed }
  func ready(_ now: Double) -> Bool { committed && peerReady && (0..<2).contains(now - seen) }

  mutating func wrap(_ packet: DUML, broadcast: Bool = false) -> DUML {
    defer { forwarding &+= 1 }
    return identity.forward(packet, sequence: forwarding, to: broadcast ? .max : peerHash)
  }

  mutating func tick(_ now: Double) -> [DUML] {
    guard !failed else { return [] }
    var packets: [DUML] = []
    if now >= report && peer.isEmpty {
      packets.append(identity.report(numbers.next()))
      report = now + 1
    }
    if now >= heartbeat {
      packets.append(.heartbeat(numbers.next()))
      heartbeat = now + 0.5
    }
    guard now - seen < 2 else { return packets }
    if now >= announce {
      let message = identity.presence(nonce: nonce, counter: counter, modes: modes)
      packets.append(identity.forward(message, sequence: forwarding))
      counter &+= 1
      announce = now + 0.5
      if counter == 3 { next = announce }
    }
    if counter >= 3, now >= next, !committed {
      if let requested {
        packets.append(wrap(completion ?? requested))
        next = now + 0.35
      } else if tries < 3 {
        let sequence = numbers.next()
        query = sequence
        packets.append(wrap(identity.query(sequence), broadcast: true))
        tries += 1
        next = now + 3
      } else { failed = true }
    }
    return packets
  }

  private static func validModes(_ b: Bytes) -> Bool {
    b.count == 5 && b.prefix(3).allSatisfy { $0 <= 7 } && b[3] <= 2 && b[4] <= 1
  }

  private mutating func beacon(_ b: Bytes, hash: UInt32, now: Double) {
    guard b.count == 55, b[0] == 5, b[51] & 64 != 0, b.word(49) != 0,
      b[1...3].elementsEqual([0, 0, 36]), b[4] != 0, now >= seen else { return }
    let id = Bytes(b[1...23])
    let serial = id.dropFirst(3).prefix(while: { $0 != 0 })
    guard id.dropFirst(3 + serial.count).allSatisfy({ $0 == 0 }) else { return }
    var expected: UInt64 = 0
    for byte in Bytes(serial) + [95, 48] { expected = (expected * 256 + UInt64(byte)) % 0xffff_fffb }
    guard expected == hash, Self.validModes(Bytes(b[24...26]) + Bytes(b[52...53])) else { return }
    guard (expectedPeer == nil || id == expectedPeer), peer.isEmpty || peer == id else {
      failed = true
      return
    }
    if let generation, generation != b.word(49) { failed = true; return }
    generation = b.word(49)
    peer = id
    peerHash = hash
    seen = now
    peerReady = b[24] >= 4 && b[52] == 2
  }

  private func capable(_ b: Bytes) -> Bool {
    guard b.count == 49, b.prefix(5).elementsEqual([0, 32, 0, 1, 0]), b.dword(5) == peerHash,
      b.word(9) == 38, Set([b[11], b[30]]) == Set<UInt8>([6, 10]) else { return false }
    for i in [11, 30] {
      guard b[i + 1] == 17, b[i + 2] == 0x20 else { return false }
      if b[i] == 10 && (b[i + 3] & 0x6c != 0 || b[i + 11] & 0x6c != 0x6c) { return false }
    }
    return true
  }

  /// Return wire replies plus at most one admitted inner application packet.
  mutating func handle(_ outer: DUML, now: Double) -> ([DUML], DUML?) {
    guard !failed else { return ([], nil) }
    if outer.from == 7, outer.to == 2, outer.set == 7, outer.id == 0x94,
      outer.body.count >= 31, outer.body[0] & 31 != 0, outer.body[3] == 2, !receivedDevice {
      receivedDevice = true
      return ([identity.report(numbers.next()), identity.report(numbers.next(), wifi: true)], nil)
    }
    guard outer.set == 0x51, outer.id == 1 else {
      let direct = outer.from == 3 && [0x0e, 0xaa, 2].contains(outer.to)
      return ([], direct && ready(now) ? outer : nil)
    }
    guard outer.from == 0x27, outer.to == 0xee, [0, 32, 64].contains(outer.flags),
      outer.body.count >= 35, let p = DUML.decode(Bytes(outer.body.dropLast(22))) else { return ([], nil) }
    let attributes = Bytes(outer.body.suffix(22))
    let hash = attributes.dword(0), destination = attributes.dword(9)
    guard attributes[4] & 15 == 2, destination == identity.hash || destination == .max else { return ([], nil) }
    let service = p.from == 0xe9 && p.to == 0xee && p.set == 0x51
    let b = p.body
    if service && p.id == 0x13 && [0, 32, 64].contains(p.flags) {
      beacon(b, hash: hash, now: now)
      return ([], nil)
    }
    guard hash == peerHash, (0..<2).contains(now - seen) else { return ([], nil) }
    guard service else { return ([], ready(now) ? p : nil) }
    var replies: [DUML] = []
    switch (p.id, p.flags) {
    case (0x1c, 64):
      guard b.count == 19, b[0] <= 1, b[1] == 0, b[2] == 0, b.dword(3) == peerHash else { break }
      var state = Bytes(b[8...12])
      if b[0] == 0 { state[3] = b[9] == 3 ? 1 : 0; state[4] = b[10] == 4 ? 1 : 0 }
      guard Self.validModes(state) else { break }
      if requested == nil || committed { modes = state }
      var reply: Bytes = [1, 2, 4]
      reply.put(identity.hash)
      reply += [requested != nil && !committed ? 0 : b[7], 0, 0, 0, 0]
      reply += modes + Bytes(repeating: 0, count: 16)
      replies.append(wrap(.service(0x1c, p.seq, reply, flags: 0xc0), broadcast: true))
    case (0x41, 128), (0x41, 192):
      guard query == p.seq, requested == nil, capable(b) else { break }
      requested = .serviceRequest(numbers.next(), modes: modes)
      next = now
    case (8, 64):
      guard requested != nil, destination == identity.hash, b == peer + identity.device + [5, 4, 4] else { break }
      replies.append(wrap(.service(8, p.seq, peer + [0], flags: 0xc0)))
      if completion == nil {
        completion = .service(6, numbers.next(), identity.device + peer + [0, 0, 0, 0, 0])
        next = now
      }
    case (6, 128), (6, 192):
      guard destination == identity.hash, completion?.seq == p.seq,
        b.count == 24, b.prefix(23).elementsEqual(identity.device) else { break }
      if b[23] == 0 { completionAck = true } else { failed = true }
    case (6, 64):
      guard requested != nil, destination == identity.hash, b.count == 51,
        b.prefix(46).elementsEqual(peer + identity.device) else { break }
      replies.append(wrap(.service(6, p.seq, peer + [b[46]], flags: 0xc0)))
      if b[46] == 0 { peerCompleted = true } else { failed = true }
    default: break
    }
    if completionAck && peerCompleted && p.id == 6 { modes = target }
    return (replies, nil)
  }
}
