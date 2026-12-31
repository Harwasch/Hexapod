import Foundation
import Testing

@testable import DroneSupport

private func point(_ t: Double, leg: Int = 0) -> FlightSample {
  FlightSample(leg: leg, time: t, camera: testPose, body: testPose)
}
private func clip(_ file: String, leg: Int = 0) -> RecordingIndex {
  RecordingIndex(
    file: file, bytes: 3, sha256: String(repeating: leg == 0 ? "a" : "b", count: 64),
    leg: leg, ptsUs: [0, 40_000, 80_000, 120_000], anchors: [[0, 0], [2, 2], [3, 3]])
}
private let first = (0..<4).map { point(Double($0) * 0.04) }

@Test func matchAcrossBatteries() throws {
  let log = first + (0..<4).map { point(10 + Double($0) * 0.04, leg: 1) }
  let files = [clip("two.MOV", leg: 1), clip("one.mp4")]
  let result = try DroneImport.align(log: log, media: files)
  #expect(result.matches.map(\.frame) == [0, 1, 2, 3, 0, 1, 2, 3])
  #expect(result.matches.last?.file == "two.MOV")
  #expect(try result.proofs.last?.align().offsetUs == 10_000_000)
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try fm.createDirectory(at: root, withIntermediateDirectories: true)
  defer { try? fm.removeItem(at: root) }
  let urls = files.map { root.appendingPathComponent($0.file) }
  for url in urls { try Data([1, 2, 3]).write(to: url) }
  let saved = try DroneImport.stage(scanID: UUID(), log: log, media: files, urls: urls, root: root)
  { _ in }
  #expect(try fm.contentsOfDirectory(atPath: saved.path).count == 4)
  try Data([1]).write(to: urls[0])
  #expect(throws: DroneImportError.self) {
    try DroneImport.stage(scanID: UUID(), log: log, media: files, urls: urls, root: root) { _ in }
  }
  #expect(try fm.contentsOfDirectory(atPath: root.path).count == 3)
}
@Test func failClosedFileMatching() {
  let file = clip("one.mov")
  for log in [
    [point(.nan)], [point(2.04)], [point(0.5), point(0.49)],
    [point(0), point(0.04), point(0.08), point(0.17)],
  ] {
    #expect(throws: DroneImportError.self) { try DroneImport.align(log: log, media: [file]) }
  }
  for files in [[clip("../two.mov")], [file, clip("ONE.MOV")], [file, clip("two.mov")]] {
    #expect(throws: DroneImportError.self) { try DroneImport.align(log: first, media: files) }
  }
  let drift = RecordingProof(
    sha256: file.sha256, leg: 0, ptsUs: file.ptsUs,
    logUs: [0, 40_000, 80_000, 160_001], anchors: file.anchors)
  #expect(throws: DroneImportError.self) { try drift.align() }
  let tie = RecordingProof(
    sha256: file.sha256, leg: 0, ptsUs: file.ptsUs,
    logUs: [0, 39_999, 40_001, 80_000, 120_000], anchors: [[0, 0], [2, 3], [3, 4]])
  #expect(throws: DroneImportError.self) { try tie.align() }
}

@Test func requireIndependentPictures() throws {
  var rows = first
  for i in rows.indices { rows[i].signature = UInt64(i + 1) }
  func index(_ pictures: [UInt64?]) throws -> RecordingIndex {
    try FrameIdentity.recording(
      file: "flight.mp4", bytes: 100, sha256: String(repeating: "a", count: 64),
      pts: [0, 40000, 80000, 120000], pictures: pictures, log: rows)
  }
  let media = try index([1, 2, 3, 4])
  #expect(try DroneImport.align(log: rows, media: [media]).matches.count == 4)
  #expect(throws: DroneImportError.self) { try index([1, 2, 2, 4]) }
  #expect(throws: DroneImportError.self) { try index([1, 2, 3, nil]) }
  #expect(throws: DroneImportError.self) { try index([1, 3, 2, 4]) }
  #expect(FrameIdentity.signature(width: 36, height: 32) { _, _ in 0 } == nil)
}

@Test func movieTimelineAndPose() throws {
  let result = try DroneImport.align(log: first, media: [clip("one.mp4")])
  let frames = try DroneArchive.frames(
    matches: result.matches, times: first.map(\.time), width: 960, height: 540, lens: testLens)
  #expect(frames.count == 4)
  #expect(SpinCapture.pose(frames[0].transform) == testPose)
  #expect(frames[0].intrinsics[2] == 480)
  #expect(throws: DroneImportError.self) {
    try DroneArchive.frames(
      matches: result.matches, times: [0, 1, 1, 2], width: 960, height: 540, lens: testLens)
  }
  let fm = FileManager.default
  let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try fm.createDirectory(at: root, withIntermediateDirectories: true)
  defer { try? fm.removeItem(at: root) }
  let movie = root.appendingPathComponent("one.mp4")
  try Data([1, 2, 3]).write(to: movie)
  try DroneArchive.publish(
    root: root, movie: movie, frames: frames, device: "test", simulated: true)
  #expect(fm.fileExists(atPath: root.appendingPathComponent("capture.hexcap").path))
}
