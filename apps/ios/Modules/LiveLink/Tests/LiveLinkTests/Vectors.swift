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
    XCTAssertEqual(schedule.next([:]).removed, [first.id])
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
      XCTAssertEqual(
        try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]), bytes)
    }
    var check = ChangeCheck()
    XCTAssertEqual(check.difference([4, 5]), 0)
    XCTAssertEqual(check.difference([0, 25]), 12)
    XCTAssertEqual(clockOffset(sent: 10, remote: 20, received: 14), 8)
  }
}
