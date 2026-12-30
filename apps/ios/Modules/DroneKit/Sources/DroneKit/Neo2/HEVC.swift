import Foundation

/// Incremental Annex B, preserving original prefixes and escaped payloads. At most one pending
/// picture and one partial NAL. Wait for a clean random-access point after loss of framing.
struct HEVC {
  private static let bound = 4 * 1024 * 1024
  private var pending: Bytes = []
  private var prefix = 0
  private var zeros = 0
  private var sei: SEI?
  private var picture = Data()
  private var firstByte = 0.0
  private var nalTime = 0.0
  private var hasSlice = false
  private var keyframe = false
  private var parameters = Set<UInt8>()
  private var synced = false

  /// The Neo can leave start-code bytes unescaped inside declared SEI payloads. Count RBSP
  /// bytes, excluding emulation prevention, and admit prefixes only between messages. Some
  /// firmware counts the final 0x80 inside the last payload (latinovicb HANDOFF).
  private struct SEI {
    enum Phase { case type, size, content, end }
    var phase = Phase.type
    var left = 0
    var zeros = 0
    var atBoundary: Bool { phase == .type || phase == .end }

    mutating func feed(_ byte: UInt8) {
      if zeros >= 2 && byte == 3 { zeros = 0; return }
      zeros = byte == 0 ? zeros + 1 : 0
      switch phase {
      case .type:
        if byte == 128 { phase = .end }
        else if byte != 255 { phase = .size }
      case .size:
        left += Int(byte)
        if byte != 255 { phase = left == 0 ? .type : .content }
      case .content:
        left -= 1
        if left == 0 { phase = .type }
      case .end: break
      }
    }
  }

  mutating func ingest(_ bytes: Bytes, arrival: Double) -> [VideoUnit] {
    guard bytes.count <= 65536, arrival.isFinite, arrival >= 0 else { self = HEVC(); return [] }
    var units: [VideoUnit] = []
    for byte in bytes {
      if byte == 0 {
        zeros += 1
        if zeros > Self.bound { self = HEVC() }
        continue
      }
      // Flush zeros that cannot belong to a prefix, including a message ending in 0x00.
      while zeros > 0 && (byte != 1 || zeros > 3 || sei?.atBoundary == false) {
        zeros -= 1
        append(0, output: &units)
      }
      if byte == 1 && zeros >= 2 {
        finishNAL()
        prefix = zeros + 1
        pending = Bytes(repeating: 0, count: zeros) + [1]
        nalTime = arrival
        sei = nil
      } else {
        for _ in 0..<zeros { append(0, output: &units) }
        append(byte, output: &units)
      }
      zeros = 0
    }
    return units
  }

  private mutating func append(_ byte: UInt8, output: inout [VideoUnit]) {
    guard prefix != 0 else { return }
    guard pending.count < Self.bound else { self = HEVC(); return }
    pending.append(byte)
    if pending.count <= prefix + 1 { return }
    let type = pending[prefix] >> 1 & 63
    if pending.count == prefix + 2 {
      if type == 39 || type == 40 { sei = SEI() }
      return
    }
    sei?.feed(byte)
    guard pending.count == prefix + 3 else { return }
    let starts = type <= 31 && byte & 128 != 0
    if hasSlice && (starts || (32...35).contains(type) || type == 39) {
      if synced {
        output.append(VideoUnit(codec: .hevc, receivedAt: firstByte, keyframe: keyframe, annexB: picture))
      }
      picture = Data()
      hasSlice = false
      keyframe = false
    }
  }

  private mutating func finishNAL() {
    guard prefix > 0 else { return }
    let n = pending.count - prefix
    guard n >= 3, pending[prefix] & 0x81 == 0, pending[prefix + 1] & 0xf8 == 0,
      pending[prefix + 1] & 7 != 0, picture.count + pending.count <= Self.bound else {
      resetPicture()
      return
    }
    let type = pending[prefix] >> 1
    if (32...34).contains(type) {
      guard pending[prefix + 1] == 1, n >= [20, 24, 5][Int(type - 32)] else { resetPicture(); return }
      parameters.insert(type)
    } else if type <= 31 {
      let first = pending[prefix + 2] & 128 != 0
      if !first && !hasSlice { resetPicture(); return }
      if first {
        keyframe = (16...23).contains(type)
        if keyframe {
          guard pending[prefix + 1] == 1, n >= 32, parameters.count == 3 else { resetPicture(); return }
          synced = true
        }
        hasSlice = true
      }
    }
    if picture.isEmpty { firstByte = nalTime }
    firstByte = min(firstByte, nalTime)
    picture.append(contentsOf: pending)
  }

  private mutating func resetPicture() {
    picture = Data()
    synced = false
    hasSlice = false
    keyframe = false
    parameters.removeAll()
  }
}
