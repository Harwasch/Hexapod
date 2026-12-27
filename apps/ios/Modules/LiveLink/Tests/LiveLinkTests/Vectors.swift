import Foundation
import XCTest

@testable import LiveLink

final class Vectors: XCTestCase {
  func testAnchorLifecycle() throws {
    var schedule = MeshSchedule()
    let id = UUID()
    let first = try XCTUnwrap(schedule.next([id: 301]).batch)
    XCTAssertEqual(first.faces, 0..<300)
    XCTAssertEqual(first.kind, .add)
    let last = try XCTUnwrap(schedule.next([id: 301]).batch)
    XCTAssertEqual(last.faces, 300..<301)
    let result = schedule.next([id: 3])
    XCTAssertEqual(result.batch?.id, first.id)
    XCTAssertEqual(result.batch?.kind, .update)
    XCTAssertEqual(result.removed, [last.id])
    // A merge drops one anchor while another stays.
    let other = UUID()
    _ = schedule.next([id: 3, other: 3])
    XCTAssertEqual(schedule.next([other: 3]).removed, [first.id])
  }
  func testStopAndEmptyFramesNeverRemove() throws {
    var schedule = MeshSchedule()
    let ids = (0..<6).map { _ in UUID() }
    let counts = Dictionary(uniqueKeysWithValues: ids.map { ($0, 600) })
    for _ in 0..<12 { _ = schedule.next(counts) }
    // A paused or re-run session delivers a frame with no mesh anchors.
    XCTAssertEqual(schedule.next([:]).removed, [])
    XCTAssertEqual(schedule.next(counts).removed, [])
    // After Stop, a reset (every anchor gone) sends nothing at all.
    let stopped = schedule.next([:], scanning: false)
    XCTAssertEqual(stopped.removed, [])
    XCTAssertNil(stopped.batch)
    XCTAssertNil(schedule.next(counts, scanning: false).batch)
  }
  func testResetForgetsAnchorsWithoutRemoves() throws {
    var schedule = MeshSchedule()
    let ids = (0..<8).map { _ in UUID() }
    let counts = Dictionary(uniqueKeysWithValues: ids.map { ($0, 300) })
    for _ in 0..<8 { _ = schedule.next(counts) }
    // Most anchors vanish in one frame: a reset, not a merge.
    let kept = Array(ids.prefix(2))
    let fresh = UUID()
    var next = Dictionary(uniqueKeysWithValues: kept.map { ($0, 300) })
    next[fresh] = 300
    XCTAssertEqual(schedule.next(next).removed, [])
    // Real merges still remove afterwards, judged against the anchors left.
    let merged = try XCTUnwrap(kept.first)
    next[merged] = nil
    XCTAssertEqual(schedule.next(next).removed.count, 1)
  }
  func testTransientLossKeepsWireIDsAndOnlySentPartsCanBeRemoved() throws {
    var schedule = MeshSchedule()
    let id = UUID()
    let first = try XCTUnwrap(schedule.next([id: 900]).batch)
    XCTAssertTrue(schedule.next([:]).removed.isEmpty)
    let next = schedule.next([id: 1])
    XCTAssertTrue(next.removed.isEmpty)
    XCTAssertEqual(next.batch?.id, first.id)
    XCTAssertEqual(next.batch?.kind, .update)
    XCTAssertTrue(schedule.next([id: 0]).removed.isEmpty)
    XCTAssertEqual(schedule.next([id: 1]).batch?.id, first.id)
  }

  func testLargeMergeRequiresContinuityBeforeRetiringSentParts() throws {
    var schedule = MeshSchedule()
    let ids = (0..<6).map { _ in UUID() }
    let counts = Dictionary(uniqueKeysWithValues: ids.map { ($0, 300) })
    var original = Set<UInt32>()
    for _ in ids { original.insert(try XCTUnwrap(schedule.next(counts).batch).id) }
    let smaller = [ids[0]: 300]
    XCTAssertTrue(schedule.next(smaller).removed.isEmpty)
    for _ in ids {
      let batch = try XCTUnwrap(schedule.next(counts).batch)
      XCTAssertTrue(original.contains(batch.id))
    }
    // A surviving anchor may shrink on the same frame as a mass loss.
    var grown = counts
    grown[ids[0]] = 600
    for _ in 0..<7 { _ = schedule.next(grown) }
    XCTAssertTrue(schedule.next(smaller).removed.isEmpty)
    XCTAssertEqual(schedule.next(counts).removed.count, 1)
    let first = schedule.next(smaller)
    XCTAssertTrue(first.removed.isEmpty)
    original.remove(try XCTUnwrap(first.batch).id)
    XCTAssertEqual(Set(schedule.next(smaller).removed), original)
    XCTAssertTrue(schedule.next(smaller).removed.isEmpty)
  }

  func testSharedVerticesKeepBothFaces() throws {
    var packet = Packet(.update, ms: 10)
    packet.values = [0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0]
    packet.indices = [0, 1, 2, 2, 1, 3]
    let copy = try Packet.decode(packet.encode())
    XCTAssertEqual(copy.values, packet.values)
    XCTAssertEqual(copy.indices, packet.indices)
  }
  func testProtocol() throws {
    var root = URL(fileURLWithPath: #filePath)
    for _ in 0..<7 { root.deleteLastPathComponent() }
    let data = try Data(contentsOf: root.appendingPathComponent("packages/live/fixtures/v1.json"))
    let v = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    let presets = try XCTUnwrap(v["presets"] as? [String: [Int]])
    for level in Level.allCases {
      let p = level.preset
      XCTAssertEqual(
        presets[level.rawValue],
        [p.kbps, p.poses, p.height, p.fps, p.depth, p.mesh ? 1 : 0, p.raw ? 1 : 0])
    }
    var dial = Dial(.idle)
    for row in try XCTUnwrap(v["steps"] as? [[Any]]) {
      dial.pin = Level(rawValue: try XCTUnwrap(row[2] as? String))
      let level = try dial.step(
        ms: XCTUnwrap(row[0] as? UInt64), difference: XCTUnwrap(row[1] as? Double))
      XCTAssertEqual(level.rawValue, row[3] as? String)
    }
    for (name, hex) in try XCTUnwrap(v["packets"] as? [String: String]) {
      var data = Data()
      for offset in stride(from: 0, to: hex.count, by: 2) {
        data.append(try XCTUnwrap(UInt8(hex.dropFirst(offset).prefix(2), radix: 16)))
      }
      let packet = try Packet.decode(data)
      XCTAssertEqual(String(describing: packet.kind), name)
      XCTAssertEqual(packet.ms, 1_797_732_123_456)
      XCTAssertEqual(try packet.encode(), data)
      XCTAssertThrowsError(try Packet.decode(data.dropLast()))
    }
    for entry in try XCTUnwrap(v["controls"] as? [[String: String]]) {
      let bytes = Data(try XCTUnwrap(entry["body"]).utf8)
      let object = try JSONSerialization.jsonObject(with: bytes)
      if (object as? [String: Any])?["k"] != nil {
        let sample = PreviewTiming(
          ms: 1_797_732_123_456, fx: 144, fy: 128, cx: 100, cy: 50, width: 200, height: 100)
        let encoder = JSONEncoder()
        encoder.outputFormatting = .sortedKeys
        if entry["topic"] == "still" {
          let still = ScanStill(
            timing: sample, pose: [0, 0, 0, 0, 0, 0, 1], jpeg: Data([1, 2, 3]))
          XCTAssertEqual(try encoder.encode(still), bytes)
        } else {
          XCTAssertEqual(try encoder.encode(sample), bytes)
        }
      }
      // Compare values, not bytes: Apple's JSONSerialization writes doubles with more digits.
      let again = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
      XCTAssertEqual(
        try JSONSerialization.jsonObject(with: again) as? NSDictionary, object as? NSDictionary)
    }
    var check = ChangeCheck()
    XCTAssertEqual(check.difference([4, 5]), 0)
    XCTAssertEqual(check.difference([0, 25]), 12)
    XCTAssertEqual(clockOffset(sent: 10, remote: 20, received: 14), 8)
  }
}
