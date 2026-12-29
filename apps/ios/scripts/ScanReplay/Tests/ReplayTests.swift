import Capture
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
  #expect(rows.first?.all.new == 0)
  #expect(rows.allSatisfy { $0.inRange.seen == $0.all.seen && $0.inRange.new == $0.all.new })
  let end = try #require(rows.last).all
  #expect(end.old > 0 && end.old < end.seen / 10)
  #expect(end.phaseTwo > end.seen * 4 / 5 && end.phaseTwo == end.new && end.new < end.seen)
  #expect(zip(rows, rows.dropFirst()).allSatisfy {
    $0.all.seen <= $1.all.seen && $0.all.new <= $1.all.new
  })
  try Data().write(to: room.appendingPathComponent("c0.u8z"))
  #expect(throws: (any Error).self) { try replay(room) { _ in } }
}

@Test func distantVoxelsStayInTheAllSeenDenominator() throws {
  let room = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: room, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: room) }
  try makeRoom(room)
  // Replace just the first view with a wall entirely outside the capture radius.
  let far = [Float](repeating: 5, count: 160 * 120)
  try far.withUnsafeBytes {
    try DepthCodec.depth.encode($0, width: 160, height: 120, rowBytes: 160 * 4)
  }.write(to: room.appendingPathComponent("d0.f32z"))
  var rows: [ScanReplay.Result] = []
  try replay(room) { rows.append($0) }
  let start = try #require(rows.first)
  #expect(start.all.seen > 0 && start.inRange.seen == 0)
  let end = try #require(rows.last)
  #expect(end.inRange.seen > 0 && end.inRange.seen + start.all.seen == end.all.seen)
  #expect(end.inRange.new == end.all.new && end.inRange.phaseTwo == end.all.phaseTwo)
  #expect(end.inRange.old == end.all.old)
}

@Test func phaseTwoStillRestartsAfterAMissedVisitAndWaitsForTheFade() {
  var baseline = PhaseTwo()
  for t in [0.0, 0.25, 1, 1.25] {
    baseline.observe(ray: [0,0,1], normal: [0,0,1], blur: 2, interior: true, time: t)
  }
  #expect(!baseline.clear(at: .infinity))
  baseline.observe(ray: [0,0,1], normal: [0,0,1], blur: 2, interior: true, time: 1.5)
  #expect(!baseline.clear(at: 1.625))
  #expect(baseline.clear(at: 1.75))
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
