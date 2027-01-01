import Testing
@testable import DroneTrack

@Test func sparseOrUnbudgetedPicturesPublishOnlyTheirWarnings() {
  let partial: [Float] = [1.5, 0, 3]
  let hints: [Float] = [0, 5.4, 0]
  hints.withUnsafeBufferPointer { buffer in
    #expect(stereoGrid(partial, 0, buffer.baseAddress) == [0, 0, 0])
    #expect(stereoGrid(partial, 0.08, buffer.baseAddress) == partial)
  }
  #expect(stereoGrid(partial, 0, nil) == nil)
  [Float](repeating: 0, count: 3).withUnsafeBufferPointer { buffer in
    #expect(stereoGrid(partial, 0, buffer.baseAddress) == nil)
  }
}
