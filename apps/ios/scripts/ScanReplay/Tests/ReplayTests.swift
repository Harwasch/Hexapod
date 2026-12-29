import Foundation
import Testing
@testable import ScanReplay

@Test func syntheticWalkReplaysCompressedDepthAndConfidence() throws {
  let room = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: room, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: room) }
  try makeRoom(room)
  var rows: [ScanReplay.Result] = []
  try replay(room) { rows.append($0) }
  #expect(rows.map(\.time) == (0...8).map(Double.init))
  #expect(rows.first?.new == 0)
  let end = try #require(rows.last)
  #expect(end.old > 0 && end.old < end.seen / 10)
  #expect(end.new > end.seen * 4 / 5 && end.new < end.seen)
  #expect(zip(rows, rows.dropFirst()).allSatisfy { $0.seen <= $1.seen && $0.new <= $1.new })
  try Data().write(to: room.appendingPathComponent("c0.u8z"))
  #expect(throws: (any Error).self) { try replay(room) { _ in } }
}
