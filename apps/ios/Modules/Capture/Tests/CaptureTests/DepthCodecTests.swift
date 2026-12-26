import Foundation
import Testing

@testable import Capture

private func golden(_ suffix: String) throws -> Data {
  var root = URL(fileURLWithPath: #filePath)
  for _ in 0..<5 { root.deleteLastPathComponent() }
  return try Data(contentsOf: root.appendingPathComponent("Fixtures/depth/depth" + suffix))
}

@Test func pythonDepthGoldenWithOddDimensionsPaddingAndExceptionalBits() throws {
  let bits: [UInt32] = [
    0x7FC1_2345, 0x8000_0000, 0x4080_0001, 0, 1, 0x7F80_0000, 0xFF80_0000, 0x7F81_2345, 0x3F80_0000,
  ]
  let mask: [UInt8] = [0, 0, 2, 0, 1, 1, 0, 0, 2]
  for codec in [DepthCodec.depth, .confidence] {
    var input = Data()
    for y in 0..<3 {
      let row = (3 * y)..<(3 * y + 3)
      if codec == .depth {
        for word in bits[row] {
          withUnsafeBytes(of: word.littleEndian) { input.append(contentsOf: $0) }
        }
      } else {
        input.append(contentsOf: mask[row])
      }
      input.append(contentsOf: [0xAB, 0xCD])
    }
    let encoded = try input.withUnsafeBytes {
      try codec.encode($0, width: 3, height: 3, rowBytes: input.count / 3)
    }
    let fixture = try golden(codec.suffix)
    #expect(encoded.prefix(12) == fixture.prefix(12))
    #if os(Linux)
      // Same zlib settings as Python. Apple may choose different DEFLATE blocks.
      #expect(encoded == fixture)
    #endif
    for data in [encoded, fixture] {
      if codec == .depth {
        #expect(try DepthCodec.metres(data, width: 3, height: 3).map(\.bitPattern) == bits)
      } else {
        #expect(try DepthCodec.mask(data, width: 3, height: 3) == mask)
      }
    }
  }
}

@Test func rejectsBadDepthHeadersStridesAndDeflateStreams() throws {
  let data = try golden(".f32z")
  for index in 0..<12 {
    var corrupt = data
    corrupt[index] ^= 1
    #expect(throws: CaptureError.self) {
      try DepthCodec.metres(corrupt, width: 3, height: 3, name: "a.f32z")
    }
  }
  for bad in [Data(data.dropLast()), data + Data([0]), try golden(".u8z")] {
    #expect(throws: CaptureError.self) { try DepthCodec.depth.inflate(bad, width: 3, height: 3) }
  }
  #expect(throws: CaptureError.self) {
    try Data(count: 35).withUnsafeBytes {
      try DepthCodec.depth.encode($0, width: 3, height: 3, rowBytes: 12)
    }
  }
}
