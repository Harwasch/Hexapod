import Foundation
import XCTest
@testable import LiveLink

final class Vectors: XCTestCase {
  func testProtocol() throws {
    var root = URL(fileURLWithPath: #filePath)
    for _ in 0..<7 { root.deleteLastPathComponent() }
    let data = try Data(contentsOf: root.appendingPathComponent("packages/live/fixtures/v1.json"))
    let v = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    let presets = try XCTUnwrap(v["presets"] as? [String: [Int]])
    for level in Level.allCases {
      let p = level.preset
      XCTAssertEqual(presets[level.rawValue], [p.kbps,p.poses,p.height,p.fps,p.depth,p.mesh ? 1 : 0,p.raw ? 1 : 0])
    }
    var dial = Dial(.idle)
    for row in try XCTUnwrap(v["steps"] as? [[Any]]) {
      dial.pin = Level(rawValue: try XCTUnwrap(row[2] as? String))
      let level = try dial.step(ms: XCTUnwrap(row[0] as? UInt64), difference: XCTUnwrap(row[1] as? Double))
      XCTAssertEqual(level.rawValue, row[3] as? String)
    }
    for (name, hex) in try XCTUnwrap(v["packets"] as? [String: String]) {
      var data = Data()
      for offset in stride(from: 0, to: hex.count, by: 2) {
        data.append(try XCTUnwrap(UInt8(hex.dropFirst(offset).prefix(2), radix: 16)))
      }
      let packet = try Packet.decode(data)
      XCTAssertEqual(String(describing: packet.kind), name)
      XCTAssertEqual(packet.ms, 1797732123456)
      XCTAssertEqual(try packet.encode(), data)
      XCTAssertThrowsError(try Packet.decode(data.dropLast()))
    }
    var check = ChangeCheck()
    XCTAssertEqual(check.difference([4,5]), 0)
    XCTAssertEqual(check.difference([0,25]), 12)
    XCTAssertEqual(clockOffset(sent: 10, remote: 20, received: 14), 8)
  }
}
