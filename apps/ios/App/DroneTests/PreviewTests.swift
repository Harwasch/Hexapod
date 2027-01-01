import DroneKit
import Foundation
import Testing

@testable import DroneSupport

@Test func previewCannotCatchUp() {
  var budget = PreviewBudget()
  func accepts(_ time: Double, _ bytes: Int = 150_000, weak: Bool = false) -> Bool {
    budget.reserve(bytes: bytes, frame: time, now: time, weak: weak)
  }
  #expect(!accepts(.nan))
  #expect(accepts(0))
  #expect(!accepts(0.999))
  #expect(!accepts(1, 150_001))
  #expect(accepts(1))
  #expect(!accepts(1))
  #expect(!accepts(3, 50_000, weak: true))
  #expect(accepts(4, 75_000, weak: true))
  #expect(!accepts(5, 75_001))
  #expect(!accepts(2, 1))
  #expect(!accepts(6, 1))
  #expect(accepts(7))
  #expect(budget.reserve(bytes: 1, frame: 8, now: 9, weak: false) == false)
}

@Test func previewCarriesTheWayBetweenPictures() throws {
  let frame = CameraFrame(time: 10, width: 2, height: 2, luma: [1, 2, 3, 4], lens: testLens)
  let depth = DepthView(
    time: 10, width: 2, height: 2, metres: [1, 1, 1, 1], lens: testLens, camera: testPose,
    relativeError: 0.02)
  // Thirty positions a second for eight seconds, the last one this picture's own.
  let path = (0...240).map { n in
    FlightSample(leg: n < 60 ? 0 : 1, time: 2 + Double(n) / 30, camera: testPose, body: testPose)
  }
  func times(since: Int) throws -> [Int] {
    let data = try #require(
      PreviewPacket.make(
        sensorID: UUID(), sequence: 1, leg: 1, epoch: 100, frame: frame, telemetry: sample(10),
        pose: estimate(10), depth: depth, jpeg: Data([255, 216, 255, 217]), weak: false,
        path: path, since: since))
    let json = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
    let points = json["path"] as? [[String: Any]] ?? []
    #expect(points.allSatisfy { ($0["body"] as? [Double])?.count == 7 })
    return points.compactMap { $0["deviceMs"] as? Int }
  }
  let second = try times(since: 9000)
  #expect(second.count == 4)
  #expect(second.allSatisfy { (9001..<10000).contains($0) })
  #expect(zip(second, second.dropFirst()).allSatisfy { $1 - $0 >= 200 })
  // After lost pictures the whole way since the last one goes, as far as the server takes it.
  let long = try times(since: -1)
  #expect((17...20).contains(long.count) && long[0] >= 6000)
  #expect(zip(long, long.dropFirst()).allSatisfy { $1 - $0 <= 300 })
  #expect(try times(since: 9950).isEmpty)
}

@Test func previewCarriesTheWayAhead() throws {
  let frame = CameraFrame(time: 10, width: 2, height: 2, luma: [1, 2, 3, 4], lens: testLens)
  let depth = DepthView(
    time: 10, width: 2, height: 2, metres: [1, 1, 1, 1], lens: testLens, camera: testPose,
    relativeError: 0.02)
  let far = (0..<30).map { World(Double($0) / 3, 1, 0) }
  let order = FlightOrder(
    FlightWish(phase: .explore), space: OpenSpace(), home: .seconds(20))
  func packet(_ flight: Telemetry.Flight, _ order: FlightOrder) throws -> [String: Any] {
    let ahead = WayAhead(ScanProgress(secondsLeft: 200.5, path: far), order, time: 10)
    let data = try #require(
      PreviewPacket.make(
        sensorID: UUID(), sequence: 1, leg: 0, epoch: 100, frame: frame,
        telemetry: sample(10, flight), pose: estimate(10), depth: depth,
        jpeg: Data([255, 216, 255, 217]), weak: false, ahead: ahead))
    return try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
  }
  let json = try packet(.flying, order)
  let points = try #require(json["ahead"] as? [[Double]])
  #expect(points.count == 12 && points[1] == [0.333, 1, 0])
  #expect(json["secondsLeft"] as? Int == 180)
  let home = FlightOrder(FlightWish(phase: .goHome), space: OpenSpace(), home: .seconds(20))
  #expect(try packet(.flying, home)["secondsLeft"] == nil)
  #expect(try packet(.landing, order)["ahead"] == nil)
  #expect(
    WayAhead(ScanProgress(path: [World(.nan, 0, 0)]), order, time: 10) == nil)
}

@Test func previewMatchesReceiver() throws {
  let frame = CameraFrame(time: 1, width: 2, height: 2, luma: [1, 2, 3, 4], lens: testLens)
  var depth = DepthView(
    time: 1, width: 2, height: 2, metres: [1, .nan, .infinity, -1], lens: testLens,
    camera: testPose, relativeError: 0.02)
  func packet(_ time: Double = 1) -> Data? {
    PreviewPacket.make(
      sensorID: UUID(), sequence: 1, leg: 1, epoch: 100, frame: frame, telemetry: sample(time),
      pose: estimate(1), depth: depth, jpeg: Data([255, 216, 255, 217]), weak: false)
  }
  let data = try #require(packet())
  let json = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
  let b64 = try #require(json["previewBase64"] as? String)
  let patch = try #require(Data(base64Encoded: b64))
  #expect(patch.prefix(4) == Data("T2KF".utf8))
  #expect(Array(patch[24...31]) == [232, 3, 0, 0, 0, 0, 0, 0])
  #expect(json["deviceMs"] as? Int == 1000)
  #expect(packet(.nan) == nil)
  depth.time = 0
  #expect(packet() == nil)
}
