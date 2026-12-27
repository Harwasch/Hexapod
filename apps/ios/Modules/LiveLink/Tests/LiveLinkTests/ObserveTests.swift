import Foundation
import XCTest

@testable import LiveLink

final class ObserveTests: XCTestCase {
  func testStopAndExplicitBuild() {
    for quality in ScanQuality.allCases {
      for improve in [true, false] {
        var flow = ScanFlow()
        let build = ScanBuild(quality: quality, keepImproving: improve)
        XCTAssertFalse(flow.submit(build))
        XCTAssertFalse(flow.accept(build))
        flow.stop()
        XCTAssertEqual(flow.phase, .choosing)
        XCTAssertTrue(flow.submit(build))
        XCTAssertFalse(flow.submit(build))
        flow.retry()
        XCTAssertTrue(flow.submit(build))
        XCTAssertTrue(flow.accept(build))
        flow.stop()
        XCTAssertFalse(flow.accept(build))
        XCTAssertEqual(flow.phase, .observing(build))
      }
    }
  }

  func testWebWins() {
    var flow = ScanFlow()
    flow.stop()
    let web = ScanBuild(quality: .fast, keepImproving: true)
    XCTAssertTrue(flow.accept(web))
    XCTAssertFalse(flow.submit(ScanBuild(quality: .max)))
    XCTAssertEqual(flow.phase, .observing(web))
  }

  func testBudget() {
    var dial = ObserveDial()
    func step(
      _ ms: UInt64, recording: Bool = false, moving: Bool = false,
      difference: Double = 0, pin: Level? = nil
    ) -> Level {
      dial.step(ms: ms, recording: recording, moving: moving, difference: difference, pin: pin)
    }
    XCTAssertEqual(step(100, recording: true, difference: 20), .scan)
    XCTAssertEqual(step(200), .watch)
    XCTAssertEqual(step(10_200), .idle)
    XCTAssertEqual(step(10_201, difference: 20), .live)
    XCTAssertEqual(step(10_202, moving: true), .live)
    XCTAssertEqual(step(18_201, moving: true), .watch)
    XCTAssertEqual(step(18_203, pin: .idle), .idle)
    XCTAssertFalse(step(18_204).preset.raw)
  }

  func testVectors() throws {
    var root = URL(fileURLWithPath: #filePath)
    for _ in 0..<7 { root.deleteLastPathComponent() }
    let data = try Data(
      contentsOf: root.appendingPathComponent("packages/live/fixtures/observe.json"))
    let v = try JSONDecoder().decode([String: String].self, from: data)
    let encoder = JSONEncoder()
    encoder.outputFormatting = .sortedKeys
    let build = try encoder.encode(ScanBuild(quality: .high, keepImproving: true))
    XCTAssertEqual(String(decoding: build, as: UTF8.self), v["build"])
    let signal = try JSONSerialization.data(
      withJSONObject: ["reason": "coverage", "tileId": "floor-7", "version": 42],
      options: [.sortedKeys])
    XCTAssertEqual(String(decoding: signal, as: UTF8.self), v["refine"])
  }
}
