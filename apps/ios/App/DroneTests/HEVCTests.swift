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
