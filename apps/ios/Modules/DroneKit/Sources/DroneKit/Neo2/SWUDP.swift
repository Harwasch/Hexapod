import Foundation

struct Delivery {
  let bytes: Bytes
  let arrival: Double
}

/// One bounded channel. Sequence numbers advance by eight modulo 65536. Never release across
/// a gap or let a queued sample acquire a fresh arrival time when a retransmission unblocks it.
struct ReceiveWindow {
  private struct Group {
    let base: UInt16
    let k, tail, size: Int
    var shards: [Int: Bytes] = [:]
    let first: Double
  }

  private var start, end: UInt16
  private var pending: [UInt16: Delivery] = [:]
  private var groups: [UInt8: Group] = [:]
  private var missing: [UInt16: UInt8] = [:]

  init(_ anchor: UInt16) {
    start = anchor & 0xfff8
    end = start
  }

  private func slots(_ a: UInt16, _ b: UInt16) -> Int {
    Int((a & 0xfff8) &- (b & 0xfff8)) >> 3
  }

  private func valid(_ b: Bytes, _ offset: Int, sequence: UInt16? = nil) -> Bool {
    let low = b.word(offset), high = b.word(offset + 2)
    let n = slots(high, low)
    guard n <= 256, slots(start, low) <= 256, slots(high, start) <= 256 else { return false }
    for point in [b.word(offset + 4), b.word(offset + 6)] where point & 1 != 0 {
      if slots(point, low) < 1 || slots(point, low) > n { return false }
    }
    guard let sequence else { return true }
    return slots(sequence, low) <= n && slots(sequence, start) >= 1 && slots(sequence, start) <= 256
  }

  mutating func observe(_ b: Bytes, at offset: Int) {
    guard offset >= 0, offset <= b.count - 8, valid(b, offset) else { return }
    let high = b.word(offset + 2)
    if slots(high, end) <= 256 {
      for _ in 0..<slots(high, end) {
        end &+= 8
        if pending[end] == nil { missing[end] = 0 }
      }
    }
    for index in 0..<2 {
      let checkpoint = b.word(offset + 4 + index * 2)
      if checkpoint & 1 != 0 {
        for (seq, state) in missing where state == index && slots(checkpoint, seq) < 256 {
          missing[seq] = state + 1
        }
      }
    }
  }

  mutating func receive(_ b: Bytes, now: Double) -> [Delivery] {
    guard (21...1472).contains(b.count) else { return [] }
    let seq = b.word(4) & 0xfff8
    guard valid(b, 8, sequence: seq), pending[seq] == nil else { return [] }
    let word = b.dword(16)
    let payload = Array(b.dropFirst(20))
    if word & 0x4000 != 0 {
      let slot = b[16], k = Int(word >> 8 & 63), index = Int(word >> 15 & 63)
      let tail = Int(word >> 21), total = k == 1 ? 2 : k + 2
      let base = seq &- UInt16(index * 8)
      guard (1...62).contains(k), index < total, payload.count % 4 == 0, tail <= payload.count,
        groups[slot] != nil || groups.count < 100 else { return [] }
      var group = groups[slot] ?? Group(base: base, k: k, tail: tail, size: payload.count, first: now)
      guard group.base == base, group.k == k, group.tail == tail, group.size == payload.count,
        group.shards[index] == nil else { return [] }
      group.shards[index] = payload
      groups[slot] = group
      if let recovered = Erasure.repair(k, group.shards) {
        for i in 0..<total {
          let number = base &+ UInt16(8 * i)
          guard (1...256).contains(slots(number, start)), pending[number] == nil else { continue }
          let data = recovered[i] ?? []
          pending[number] = Delivery(bytes: i == k - 1 ? Array(data.prefix(tail)) : data, arrival: group.first)
          missing[number] = nil
        }
        groups[slot] = nil
      }
      let length = index >= k ? 0 : (index == k - 1 ? tail : payload.count)
      pending[seq] = Delivery(bytes: Array(payload.prefix(length)), arrival: now)
    } else {
      pending[seq] = Delivery(bytes: payload, arrival: now)
    }
    missing[seq] = nil
    observe(b, at: 8)
    var delivered: [Delivery] = []
    while let next = pending.removeValue(forKey: start &+ 8) {
      start &+= 8
      if !next.bytes.isEmpty { delivered.append(next) }
    }
    if slots(end, start) > 256 { end = start }
    return delivered
  }

  func ack(compressed: Bool) -> Bytes {
    var b: Bytes = []
    b.put(start)
    b.put(end)
    let holes = missing.keys.sorted { slots($0, start) < slots($1, start) }
    if compressed {
      guard let first = holes.first, let last = holes.last else { return b + [0, 0, 0, 0] }
      let n = slots(last, first) + 1
      b.put(UInt16(n))
      b.put(UInt16(slots(first, start)))
      b += Bytes(repeating: 255, count: (n + 3) / 4)
      for hole in holes {
        let i = slots(hole, first)
        b[8 + i / 4] ^= (3 ^ (missing[hole] ?? 0)) << (2 * (i % 4))
      }
    } else {
      b.put(UInt16(holes.count))
      for hole in holes { b.put(hole | UInt16(missing[hole] ?? 0) << 1) }
    }
    return b
  }
}

struct SWUDP {
  let session: UInt16
  let anchor: UInt16
  private(set) var flags: UInt16?
  private var video, control: ReceiveWindow
  private var sent: UInt16
  private var slot: UInt8 = 1
  private(set) var awaiting: Bytes?

  init(session: UInt16 = .random(in: 0x1000...0xfffe), anchor: UInt16 = .random(in: 0x1000..<0xf000)) {
    self.session = session
    self.anchor = anchor & 0xfff8
    sent = self.anchor
    video = ReceiveWindow(sent)
    control = ReceiveWindow(sent)
  }

  func envelope(_ kind: UInt8, _ payload: Bytes, seq: UInt16 = 0) -> Bytes {
    guard payload.count <= 1464 else { return [] }
    var b: Bytes = []
    b.put(UInt16(0x8008 + payload.count))
    b.put(session)
    b.put(seq)
    b.append(kind)
    b.append(b.reduce(0, ^))
    return b + payload
  }

  var syn: Bytes {
    var b: Bytes = []
    b.put(anchor)
    b += [100, 0, 100, 0, 192, 5, 20, 0, 0, 100, 0, 0, 1, 144, 1, 192, 5, 20, 0,
      0, 100, 0, 20, 0, 100, 0, 192, 5, 20, 0, 0, 100, 0, 1, 1, 4, 1, 2]
    return envelope(0, b)
  }

  private func window(_ high: UInt16) -> Bytes {
    var b: Bytes = []
    b.put(sent)
    b.put(high)
    return b + [0, 0, 0, 0]
  }

  mutating func reliable(_ bytes: Bytes) -> Bytes? {
    guard awaiting == nil, (1...1452).contains(bytes.count) else { return nil }
    let next = sent &+ 8
    let packet = envelope(5, window(next) + [slot, 1, 0, 0] + bytes, seq: next)
    awaiting = packet
    slot &+= 1
    return packet
  }

  func qos(_ bytes: Bytes = []) -> Bytes {
    let compressed = (flags ?? 1) & 1 != 0
    var b = video.ack(compressed: compressed) + control.ack(compressed: compressed)
    b += window(awaiting == nil ? sent : sent &+ 8)
    guard bytes.count <= 1462 - b.count else { return [] }
    b.put(UInt16(bytes.count))
    return envelope(4, b + bytes)
  }

  enum Input {
    case accepted, state(Bytes), video([Delivery]), control([Delivery])
  }

  mutating func receive(_ b: Bytes, now: Double) -> Input? {
    guard (8...1472).contains(b.count), b.word(0) == 0x8000 + b.count,
      b.word(2) == session, b.prefix(8).reduce(0, ^) == 0 else { return nil }
    if flags == nil {
      guard b[6] == 0, b.count == 15, b[8] == 1, b.word(9) <= 15 else { return nil }
      flags = b.word(9)
      return .accepted
    }
    switch b[6] {
    case 1:
      guard b.count >= 34, b.word(28) <= 20 else { return nil }
      let i = 32 + (Int(b.word(28)) + 3) / 4
      guard b.count >= i + 2, b.word(i) == b.count - i - 2 else { return nil }
      if awaiting != nil && b.word(24) == sent &+ 8 { sent &+= 8; awaiting = nil }
      video.observe(b, at: 8)
      control.observe(b, at: 16)
      return .state(Array(b.dropFirst(i + 2)))
    case 2: return .video(video.receive(b, now: now))
    case 3: return .control(control.receive(b, now: now))
    default: return nil
    }
  }
}
