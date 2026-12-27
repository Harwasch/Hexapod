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

extension PlaceTests {
  func testExplicitNewStartsFinal() throws {
    var request = PlaceRequest(location: nil)
    request.choice = "new"
    let body = try XCTUnwrap(JSONSerialization.jsonObject(with: request.start(UUID())) as? [String: Any])
    XCTAssertEqual(body["choice"] as? String, "new")
    XCTAssertEqual(body["provisional"] as? Bool, false)
  }

  func testInterruptedPairsDoNotSpendStartupStills() {
    var schedule = SurfaceSchedule()
    // Two depth-only sends fail before their matching JPEG can be published.
    XCTAssertEqual(schedule.topic(at: 0, pending: false), "still")
    XCTAssertEqual(schedule.topic(at: 0.5, pending: false), "still")
    XCTAssertEqual(schedule.topic(at: 1, pending: false), "still")
  }

  func testReconnectKeepsOnlyAcknowledgedPairsInTheSameRoom() {
    var schedule = SurfaceSchedule()
    schedule.connected(room: "one", sensor: "a")
    schedule.sending(1)
    schedule.sending(2)
    schedule.acknowledge(1)
    schedule.acknowledge(1)
    schedule.connected(room: "one", sensor: "a")
    schedule.acknowledge(2) // stale receipt
    XCTAssertEqual(schedule.topic(at: 2, pending: false), "still")
    schedule.sending(3)
    XCTAssertEqual(schedule.topic(at: 2.5, pending: false), "surface.v1")
    schedule.acknowledge(3)
    schedule.connected(room: "one", sensor: "a")
    XCTAssertNil(schedule.topic(at: 2.6, pending: false))
    XCTAssertEqual(schedule.topic(at: 3, pending: false), "surface.v1")
    schedule.connected(room: "two", sensor: "a")
    XCTAssertEqual(schedule.topic(at: 3.5, pending: false), "still")
    schedule.sending(4)
    schedule.sending(5)
    // Older buildup never acknowledges. Retry both on the next connection.
    schedule.connected(room: "two", sensor: "a")
    schedule.sending(6)
    XCTAssertEqual(schedule.topic(at: 4, pending: false), "still")
  }

  func testSurfacePairCadenceAndBudget() throws {
    var schedule = SurfaceSchedule()
    XCTAssertEqual(schedule.topic(at: 1, pending: false), "still")
    schedule.sending(1000)
    XCTAssertNil(schedule.topic(at: 1.499, pending: false))
    XCTAssertEqual(schedule.topic(at: 1.5, pending: false), "still")
    schedule.sending(1500)
    XCTAssertEqual(schedule.topic(at: 2, pending: false), "surface.v1")
    var holding = SurfaceSchedule()
    XCTAssertEqual(holding.topic(at: 0, pending: true), "surface.v1")
    let timing = PreviewTiming(ms: 42, fx: 1, fy: 1, cx: 0.5, cy: 0.5, width: 1, height: 1)
    let pose: [Float] = [0, 0, 0, 0, 0, 0, 1]
    var depth = Packet(.depth, ms: 42)
    depth.width = 80
    depth.height = 60
    depth.indices = Array(repeating: 1000, count: 4800)
    let pair = try XCTUnwrap(SurfacePair(depth: depth, timing: timing, pose: pose) { width in
      Data(repeating: 1, count: width == 320 ? 12000 : 7000)
    })
    XCTAssertLessThan(pair.still.count, 15 * 1024)
    XCTAssertEqual(pair.replay.map(\.topic), ["depth", "surface.v1"])
    XCTAssertEqual(pair.replay.map(\.data), [pair.depth, pair.still])
    XCTAssertNil(SurfacePair(depth: depth, timing: timing, pose: pose) { _ in
      Data(repeating: 1, count: 16000)
    })
    XCTAssertEqual(try Packet.decode(pair.depth).ms, 42)
    XCTAssertEqual((try JSONSerialization.jsonObject(with: pair.still) as? [String: Any])?["ms"] as? Int, 42)
    XCTAssertNil(SurfacePair(depth: Packet(.depth, ms: 43), timing: timing, pose: pose) { _ in Data([1]) })
  }
}
