import Foundation
import XCTest
@testable import LiveLink

final class LinkTests: XCTestCase {
  func testAxialMillimetresAndLittleEndianClock() throws {
    var p = Packet(.depth, ms: 0x0102030405060708)
    p.width = 2
    p.height = 1
    p.indices = [0, 1000]
    XCTAssertEqual(Array(try p.encode()), [1, 4, 8, 7, 6, 5, 4, 3, 2, 1, 2, 0, 1, 0, 0, 0, 232, 3])
    p.width = 1
    XCTAssertThrowsError(try p.encode())
  }

  func testInvalidIndicesAndTrailingData() throws {
    var p = Packet(.update, ms: 42)
    p.values = [0, 0, 0, 1, 0, 0, 0, 1, 0]
    p.indices = [0, 1, 3]
    XCTAssertThrowsError(try p.encode())
    p.indices[2] = 2
    var bytes = try p.encode()
    bytes.append(0)
    XCTAssertThrowsError(try Packet.decode(bytes))
    bytes[0] = 2
    XCTAssertThrowsError(try Packet.decode(bytes.dropLast()))
  }

  func testPinDoesNotShortenBurstOrStartRecording() {
    var d = Dial(.watch)
    d.pin = .idle
    XCTAssertEqual(d.step(ms: 100, difference: 12), .idle)
    d.pin = nil
    XCTAssertEqual(d.step(ms: 8099, difference: 0), .live)
    XCTAssertEqual(d.step(ms: 8100, difference: 0), .watch)
    XCTAssertEqual(d.base, .watch)
  }

  func testChangeResetsAfterDiscontinuity() {
    var check = ChangeCheck()
    XCTAssertEqual(check.difference([255, 0]), 0)
    XCTAssertEqual(check.difference([0, 255]), 255)
    XCTAssertEqual(check.difference([]), 0)
    XCTAssertEqual(check.difference([21]), 0)
    XCTAssertEqual(check.difference([9]), 12)
  }

  func testClockOffsetBothSignsAndFractionalMidpoint() {
    XCTAssertEqual(clockOffset(sent: 101, remote: 100, received: 108), -4.5)
    XCTAssertEqual(clockOffset(sent: 101, remote: 109, received: 108), 4.5)
  }

  func testObserveAcceptsWinningRemoteChoiceDuringSubmit() {
    var flow = ScanFlow()
    flow.stop()
    XCTAssertTrue(flow.submit(ScanBuild(quality: .max)))
    let remote = ScanBuild(quality: .high, keepImproving: true)
    XCTAssertTrue(flow.accept(remote))
    flow.retry()
    XCTAssertEqual(flow.phase, .observing(remote))
  }
}

extension LinkTests {
  func testRoomRetriesTransientFailuresAtCappedRateUntilCancelled() {
    var retry = RoomStartRetry()
    XCTAssertEqual(retry.next(status: nil), .milliseconds(500))
    XCTAssertEqual(retry.next(status: 503), .seconds(1))
    XCTAssertEqual(retry.next(status: 408), .seconds(2))
    XCTAssertEqual(retry.next(status: 429), .seconds(4))
    for _ in 0..<100 { XCTAssertEqual(retry.next(status: nil), .seconds(8)) }
    for status in [400, 401, 403, 409, 422] {
      var fresh = RoomStartRetry()
      XCTAssertNil(fresh.next(status: status))
    }
  }
}
