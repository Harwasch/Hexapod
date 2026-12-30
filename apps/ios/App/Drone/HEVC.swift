import Foundation

/// VideoToolbox consumes big-endian length-prefixed NALs, with VPS/SPS/PPS on the format.
struct HEVCSample {
  let parameters: [Int: Data]
  let payload: Data

  init?(_ data: Data) {
    guard (6...8_388_608).contains(data.count) else { return nil }
    let bytes = Array(data)
    var units = [Range<Int>]()
    var zeros = 0
    var start = 0
    for (i, b) in bytes.enumerated() {
      if b == 0 {
        zeros += 1
        continue
      }
      if b == 1 && zeros >= 2 {
        if start > 0 { units.append(start..<(i - zeros)) }
        start = i + 1
      } else if start == 0 {
        return nil
      }
      zeros = 0
      if units.count > 1024 { return nil }
    }
    guard start > 0 else { return nil }
    units.append(start..<(bytes.count - zeros))
    var params = [Int: Data]()
    var content = Data()
    for range in units {
      guard range.count >= 3, bytes[range.lowerBound] & 128 == 0,
        bytes[range.lowerBound + 1] & 7 != 0
      else { return nil }
      let type = Int(bytes[range.lowerBound] >> 1)
      if (32...34).contains(type) {
        guard range.count <= 65535 else { return nil }
        params[type] = Data(bytes[range])
      } else if type < 32 {
        withUnsafeBytes(of: UInt32(range.count).bigEndian) { content.append(contentsOf: $0) }
        content.append(contentsOf: bytes[range])
      }
    }
    parameters = params
    payload = content
  }
}
