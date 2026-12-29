import Foundation
import LiveSplat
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
  #expect(rows.allSatisfy { $0.new <= $0.sustainedSharp && $0.sustainedSharp <= $0.inRange && $0.inRange <= $0.seen })
  let end = try #require(rows.last)
  #expect(end.inRange == end.seen)
  #expect(end.sustainedSharp < end.seen && end.clearSharp == end.new)
  #expect(end.old > 0 && end.old < end.seen / 10)
  #expect(end.new > end.seen * 4 / 5 && end.new < end.seen)
  #expect(zip(rows, rows.dropFirst()).allSatisfy { $0.seen <= $1.seen && $0.new <= $1.new })
  try Data().write(to: room.appendingPathComponent("c0.u8z"))
  #expect(throws: (any Error).self) { try replay(room) { _ in } }
}

@Test func journalChecksDisappearingVerticesAndDetectsLostClears() throws {
  let id = UUID()
  func mesh(_ x: Float) -> Data {
    ScanMesh(vertices: [[x,0,0], [1,0,0], [0,1,0]],
      faces: [.init([0,1,2], classification: 0)]).encoded()
  }
  let first = mesh(0), next = mesh(0.5)
  let pose = #"{"x":[1,0,0],"y":[0,1,0],"z":[0,0,1],"origin":[2,0,0]}"#
  func snapshot(_ time: Int, offset: Int) -> String {
    #"{"mesh":{"time":\#(time),"anchor":"\#(id)","ply":{"offset":\#(offset),"bytes":\#(first.count)}}}"#
  }
  let events = [
    #"{"frame":{"index":0,"time":100}}"#,
    #"{"anchors":{"time":100,"changed":["\#(id)",\#(pose)],"removed":[]}}"#,
    snapshot(100, offset: 0), snapshot(101, offset: 0), snapshot(102, offset: first.count),
    #"{"anchors":{"time":103,"changed":[],"removed":["\#(id)"]}}"#,
  ]
  let log = Data(events.map { "{\"version\":1,\"event\":\($0)}\n" }.joined().utf8)
  let audit = try MeshAudit(log: log, binary: first + next)
  var map = ScanCoverage()
  let point = V(2,0,0)
  let seen = [ScanCoverage.key(point): Visibility(point: point)]
  for i in 0...5 {
    map.observe(point: point, normal: [0,0,1], camera: [2,0,1], time: Double(i) / 10, blurPixels: 0)
  }
  try audit.advance(time: 1, map: map, seen: seen)
  #expect(audit.snapshots == 2 && audit.revisions == 0)
  try audit.advance(time: 3, map: map, seen: seen, final: true)
  #expect(audit.revisions == 1)
  #expect(audit.affected == [ScanCoverage.key(point)])
  #expect(throws: MeshAudit.Failure.regressed) {
    try audit.advance(time: 4, map: ScanCoverage(), seen: seen, final: true)
  }
  let short = try MeshAudit(log: log, binary: first)
  #expect(throws: (any Error).self) {
    try short.advance(time: 2, map: map, seen: seen)
  }
}
