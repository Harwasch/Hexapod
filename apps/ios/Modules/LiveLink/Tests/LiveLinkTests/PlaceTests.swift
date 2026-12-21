import Foundation
import XCTest
@testable import LiveLink

final class PlaceTests: XCTestCase {
  func testT2KeyframeAndAdmission() throws {
    let timing = PreviewTiming(ms: 20, fx: 2, fy: 1, cx: 1, cy: 0.5, width: 2, height: 1)
    var packet = Packet(.depth, ms: 20)
    packet.width = 2
    packet.height = 1
    packet.indices = [1000, 0]
    let pose: [Float] = [0, 0, 0, 0, 0, 0, 1]
    let jpeg = Data([255, 216])
    let frame = try XCTUnwrap(PlaceFrame(pose: pose, timing: timing, depth: packet, jpeg: jpeg))
    XCTAssertEqual(Array(frame.patch), [
      84, 50, 75, 70, 2, 0, 1, 0, 0, 0, 128, 63, 0, 0, 128, 63, 0, 0, 0, 63,
      0, 0, 0, 63, 232, 3, 0, 0, 255, 216,
    ])
    packet.indices = [0, 0]
    XCTAssertNil(PlaceFrame(pose: pose, timing: timing, depth: packet, jpeg: jpeg))
    var request = PlaceRequest(location: nil)
    request.keyframes = [frame, frame]
    let id = UUID()
    let initial = try XCTUnwrap(JSONSerialization.jsonObject(with: request.start(id)) as? [String: Any])
    XCTAssertEqual(initial["scanId"] as? String, id.uuidString)
    XCTAssertEqual((initial["keyframes"] as? [Any])?.count, 1)
    XCTAssertNil(initial["location"])
    XCTAssertNil(initial["placeId"])
    XCTAssertEqual(initial["provisional"] as? Bool, true)
    XCTAssertEqual(PlaceLocation(latitude: 0.00012, longitude: 0).latitude, 0.0001)
    request.choice = "new"
    let match = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
    XCTAssertEqual(match["choice"] as? String, "new")
    XCTAssertNil(match["scanId"])
  }
}

extension PlaceTests {
  @MainActor func testStopAndLateChoice() async {
    let prompt = PlacePrompt()
    let first = UUID()
    let next = UUID()
    let data = Data([1])
    prompt.begin(first)
    let pending = Task { await prompt.ask(data, for: first) }
    while prompt.thumbnail == nil { await Task.yield() }
    prompt.end()
    let stopped = await pending.value
    XCTAssertFalse(stopped)
    prompt.begin(next)
    let choice = Task { await prompt.ask(data, for: next) }
    while prompt.thumbnail == nil { await Task.yield() }
    let late = await prompt.ask(data, for: first)
    XCTAssertFalse(late)
    XCTAssertEqual(prompt.thumbnail, data)
    prompt.choose(true)
    let accepted = await choice.value
    XCTAssertTrue(accepted)
    XCTAssertNil(prompt.thumbnail)
  }
}

extension PlaceTests {
  func testExistingPlaceIsExplicitAtAdmission() throws {
    let request = PlaceRequest(location: nil)
    let scene = UUID(), scan = UUID()
    let initial = try XCTUnwrap(JSONSerialization.jsonObject(with: request.start(scan, placeID: scene)) as? [String: Any])
    XCTAssertEqual(initial["placeId"] as? String, scene.uuidString)
    XCTAssertEqual(initial["scanId"] as? String, scan.uuidString)
    XCTAssertEqual(initial["provisional"] as? Bool, false)
    XCTAssertNil(initial["choice"])
  }
}

extension PlaceTests {
  @MainActor func testOfferCarriesOverlayAndClearsOnAnswer() async {
    let prompt = PlacePrompt()
    let scan = UUID()
    let offer = PlaceOffer(thumbnail: Data([1]), overlay: Data([2]), autoJoin: 2)
    prompt.begin(scan)
    let pending = Task { await prompt.ask(offer, for: scan) }
    while prompt.offer == nil { await Task.yield() }
    XCTAssertEqual(prompt.offer, offer)
    XCTAssertEqual(prompt.thumbnail, Data([1]))
    prompt.choose(true)
    let joined = await pending.value
    XCTAssertTrue(joined)
    XCTAssertNil(prompt.offer)
  }
}
