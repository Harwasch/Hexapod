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
    XCTAssertEqual(initial["provisional"] as? Bool, true)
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

extension PlaceTests {
  /// The place-scenes start payload: camelCase, optional, flattened into the start body.
  func testStartCarriesPlaceGPSHeadingAndARSession() throws {
    let place = UUID(), scan = UUID(), session = UUID(), previous = UUID()
    var request = PlaceRequest(location: PlaceLocation(latitude: 45.123456, longitude: -93.5,
      horizontalAccuracyM: 6, headingDeg: 271.5, headingAccuracyDeg: 12))
    request.session = ScanSession(arSessionId: session, previousScanId: previous,
      trackingResets: 2, relocalized: true, relocalizedAt: Date(timeIntervalSince1970: 1_767_000_000))
    let body = try XCTUnwrap(
      JSONSerialization.jsonObject(with: request.start(scan, placeID: place)) as? [String: Any])
    XCTAssertEqual(Set(body.keys), [
      "scanId", "name", "placeId", "provisional", "location", "keyframes",
      "arSessionId", "previousScanId", "trackingResets", "relocalized", "relocalizedAt",
    ])
    XCTAssertEqual(body["placeId"] as? String, place.uuidString)
    XCTAssertEqual(body["arSessionId"] as? String, session.uuidString)
    XCTAssertEqual(body["previousScanId"] as? String, previous.uuidString)
    XCTAssertEqual(body["trackingResets"] as? Int, 2)
    XCTAssertEqual(body["relocalized"] as? Bool, true)
    XCTAssertEqual(body["relocalizedAt"] as? String, "2025-12-29T09:20:00Z")
    XCTAssertNil(body["walkedM"])
    let location = try XCTUnwrap(body["location"] as? [String: Any])
    XCTAssertEqual(Set(location.keys),
      ["latitude", "longitude", "horizontalAccuracyM", "headingDeg", "headingAccuracyDeg"])
    XCTAssertEqual(location["latitude"] as? Double, 45.1235)
    XCTAssertEqual(location["headingDeg"] as? Double, 271.5)
    // Match never carries the session fields.
    let match = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
    XCTAssertEqual(Set(match.keys), ["location", "keyframes"])
  }

  func testHeadingTravelsOnlyWithItsAccuracy() throws {
    let bare = PlaceLocation(latitude: 1, longitude: 2, headingDeg: 90)
    XCTAssertNil(bare.headingDeg)
    let invalid = PlaceLocation(latitude: 1, longitude: 2, headingDeg: 90, headingAccuracyDeg: -1)
    XCTAssertNil(invalid.headingDeg)
    let body = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(bare)) as? [String: Any])
    XCTAssertEqual(Set(body.keys), ["latitude", "longitude"])
  }

  /// Older servers reject extra fields: a nil field is left out, never sent as null.
  func testStartAndMatchBodiesNeverCarryNullKeys() throws {
    func text(_ data: Data) -> String { String(decoding: data, as: UTF8.self) }
    var request = PlaceRequest(location: PlaceLocation(latitude: 1, longitude: 2))
    request.session = ScanSession(arSessionId: UUID())
    let start = try request.start(UUID())
    XCTAssertFalse(text(start).contains("null"), text(start))
    let body = try XCTUnwrap(JSONSerialization.jsonObject(with: start) as? [String: Any])
    XCTAssertEqual(Set(body.keys), ["scanId", "name", "provisional", "location", "keyframes", "arSessionId"])
    let bare = try PlaceRequest(location: nil).start(UUID())
    XCTAssertFalse(text(bare).contains("null"), text(bare))
    let bareBody = try XCTUnwrap(JSONSerialization.jsonObject(with: bare) as? [String: Any])
    XCTAssertEqual(Set(bareBody.keys), ["scanId", "name", "provisional", "keyframes"])
    let match = try JSONEncoder().encode(PlaceRequest(location: nil))
    XCTAssertEqual(text(match), #"{"keyframes":[]}"#)
  }
}
