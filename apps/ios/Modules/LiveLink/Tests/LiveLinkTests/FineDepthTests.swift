import Foundation
import Testing
@testable import LiveLink

/// The same bytes are read back in tools/live/tests/test_shape.py.
let fineDepthVector =
  "01e803000000000000040003000000803f000000400000404000000000000000000000000000"
  + "00803f0000003f0000403f0000003f0000003fe9030006000101010000000003000000000000"
  + "0000000000a300"

@Test func fineDepthMatchesTheServersReader() throws {
  let grid = FineDepth(width: 4, height: 3, depth: [
    1000, 1002, 0, 996,
    0, 1000, 1000, 1000,
    0, 0, 0, 0,
  ], sure: [true, true, false, false, false, true, false, true, false, false, false, false])
  let sent = grid.encode(ms: 1000, pose: [1, 2, 3, 0, 0, 0, 1], k: [0.5, 0.75, 0.5, 0.5]) { $0 }
  let data = try #require(sent)
  #expect(data.map { String(format: "%02x", $0) }.joined() == fineDepthVector)
}

@Test func fineDepthRefusesWhatTheLaneCannotCarry() {
  let grid = FineDepth(width: 128, height: 96, depth: .init(repeating: 1500, count: 128 * 96),
    sure: .init(repeating: true, count: 128 * 96))
  let pose: [Float] = [0, 0, 0, 0, 0, 0, 1]
  #expect(grid.encode(ms: 1, pose: pose, k: [1, 1, 0.5, 0.5]) { $0 } == nil)
  #expect(grid.encode(ms: 1, pose: pose, k: [1, 1, 0.5, 0.5]) { $0.prefix(9000) } != nil)
  #expect(grid.encode(ms: 1, pose: [.nan, 0, 0, 0, 0, 0, 1], k: [1, 1, 0.5, 0.5]) { $0.prefix(9) } == nil)
  #expect(grid.encode(ms: 1, pose: pose, k: [1, 1, 0.5, 0.5]) { _ in nil } == nil)
}
