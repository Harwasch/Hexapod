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

@Test func incompressiblePhoneSizedRasterAndLegacyDepth() throws {
  // Deterministic words exercise all four byte planes, including arbitrary NaNs.
  var state: UInt32 = 17
  let bits = (0..<(256 * 192)).map { _ -> UInt32 in
    state = state &* 1_664_525 &+ 1_013_904_223
    return state
  }
  let raw = bits.withUnsafeBytes { Data($0) }
  let encoded = try raw.withUnsafeBytes {
    try DepthCodec.depth.encode($0, width: 256, height: 192, rowBytes: 1024)
  }
  let decoded = try DepthCodec.metres(encoded, width: 256, height: 192, name: "depth.f32z")
  #expect(decoded.map(\.bitPattern) == bits)
  let legacy = try DepthCodec.metres(raw, width: 256, height: 192, name: "depth.f32")
  #expect(legacy.map(\.bitPattern) == bits)
}

@Test func manifestRequiresValidCompressedMembersAndInventoriesStoredSizes() throws {
  let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: root) }
  let writer = try CaptureBundleWriter(directory: root, device: "simulated")
  let ref = DepthReference(file: "depth.f32z", confidence: "depth.u8z", width: 3, height: 3)
  let frame = CaptureFrame(
    index: 0, timestamp: 0, transform: Array(repeating: 0, count: 16),
    intrinsics: Array(repeating: 0, count: 9), imageWidth: 3, imageHeight: 3,
    trackingState: "normal", depth: ref)
  let depth = try golden(".f32z")
  let mask = try golden(".u8z")
  try Data([1]).write(to: root.appendingPathComponent("rgb.mov"))
  try depth.write(to: root.appendingPathComponent(ref.file))
  try mask.dropLast().write(to: root.appendingPathComponent(ref.confidence))
  #expect(throws: CaptureError.self) { try writer.append(frame) }
  try mask.write(to: root.appendingPathComponent(ref.confidence))
  try writer.append(frame)
  let manifest = try writer.finish()
  #expect(manifest.depthFrameCount == 1 && manifest.smoothedDepthFrameCount == 0)
  #expect(manifest.files.contains { $0.path == ref.file && $0.bytes == depth.count })
  #expect(manifest.files.contains { $0.path == ref.confidence && $0.bytes == mask.count })
}
