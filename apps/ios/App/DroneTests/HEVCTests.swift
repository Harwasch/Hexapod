import DroneKit
import Foundation
import Testing

@testable import DroneSupport

@Test func hevcFraming() throws {
  let bytes = Data([
    0, 0, 0, 1, 64, 1, 2, 0, 0, 1, 66, 1, 3, 0, 0, 1, 68, 1, 4, 0, 0, 1, 38, 1, 6, 0, 0, 3, 1,
  ])
  let sample = try #require(HEVCSample(bytes))
  #expect(sample.parameters[34] == Data([68, 1, 4]))
  #expect(sample.payload == Data([0, 0, 0, 7, 38, 1, 6, 0, 0, 3, 1]))
  for i in bytes.indices { _ = HEVCSample(bytes.prefix(i)) }
  #expect(HEVCSample(Data([0, 0, 1, 0, 0, 1])) == nil)
  #expect(HEVCSample(Data([0, 0, 1, 255, 1, 6])) == nil)
  #expect(HEVCSample(bytes + Data([0, 0, 1])) == nil)
}

// The drone leaves a start code inside its metadata. Cutting there hands the decoder a false VPS.
@Test func metadataCannotReplaceDecoderSettings() throws {
  let vps: [UInt8] = [64, 1, 2, 3, 4]
  let metadata: [UInt8] = [78, 1, 5, 8, 0, 0, 1, 64, 1, 9, 9, 9, 128]
  var bytes = Data()
  for nal in [vps, [66, 1, 3], [68, 1, 4], metadata, [38, 1, 6]] {
    bytes += Data([0, 0, 0, 1]) + Data(nal)
  }
  let sample = try #require(HEVCSample(bytes))
  #expect(sample.parameters[32] == Data(vps))
  #expect(sample.payload == Data([0, 0, 0, 3, 38, 1, 6]))
}
