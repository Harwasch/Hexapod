import Foundation

/// The depth the server builds the live surface from, on topic `depth.fine.v1`: finer than the
/// 80 x 60 preview, saying which returns the LiDAR is sure of, with its own pose and lens so that
/// no lost pose packet can waste it. The preview `depth` stays as it is, for the pictures.
public struct FineDepth: Sendable {
  public static let topic = "depth.fine.v1"
  /// Pictures a second. More add little surface and more noise (measured on real scans).
  public static let hz = 5
  /// Largest message on LiveKit's reliable lane, with room for its envelope.
  public static let most = 15 * 1024 - 256
  /// Tried in this order until one fits.
  public static let sizes = [(w: 128, h: 96), (w: 96, h: 72), (w: 80, h: 60)]

  public let width, height: Int
  /// Millimetres, 0 where unknown. Row by row from the top, like the preview.
  public let depth: [UInt16]
  /// High confidence. The others count for little, until a better look replaces them.
  public let sure: [Bool]

  public init(width: Int, height: Int, depth: [UInt16], sure: [Bool]) {
    precondition(depth.count == width * height && sure.count == depth.count)
    self.width = width
    self.height = height
    self.depth = depth
    self.sure = sure
  }

  /// 2 mm steps from the last known depth in the row, folded to small positive numbers with 0 for
  /// unknown. All low bytes, then all high bytes, then one bit each for `sure`, lowest bit first.
  func packed() -> Data {
    var low = Data(capacity: 2 * depth.count)
    var high = Data(capacity: depth.count)
    var start: Int32 = 0
    for y in 0..<height {
      var last = start
      var first = true
      for x in 0..<width {
        let value = Int32(depth[y * width + x]) / 2
        var code: Int32 = 0
        if value > 0 {
          let step = value - last
          code = (step >= 0 ? 2 * step : -2 * step - 1) + 1
          last = value
          if first { start = value }
          first = false
        }
        low.append(UInt8(truncatingIfNeeded: code))
        high.append(UInt8(truncatingIfNeeded: code >> 8))
      }
    }
    low.append(high)
    for from in stride(from: 0, to: sure.count, by: 8) {
      var bits: UInt8 = 0
      for i in from..<min(from + 8, sure.count) where sure[i] { bits |= 1 << UInt8(i - from) }
      low.append(bits)
    }
    return low
  }

  /// Nil when it does not fit the lane. `deflate` makes a raw deflate stream (RFC 1951).
  public func encode(ms: UInt64, pose: [Float], k: [Float], deflate: (Data) -> Data?) -> Data? {
    guard pose.count == 7, k.count == 4, (pose + k).allSatisfy(\.isFinite),
      let body = deflate(packed()) else { return nil }
    var data = Data([1])
    func write<T: FixedWidthInteger>(_ x: T) {
      withUnsafeBytes(of: x.littleEndian) { data.append(contentsOf: $0) }
    }
    write(ms)
    write(UInt16(width))
    write(UInt16(height))
    for value in pose + k { write(value.bitPattern) }
    data.append(body)
    return data.count <= Self.most ? data : nil
  }
}
