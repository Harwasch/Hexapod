import DroneKit
import Foundation
import Testing

@testable import DroneTrack

private func tieFixture(_ angle: Double = 0) throws -> GlobeTie {
  let origin = try #require(
    GPSMeasurement(
      time: 0, latitude: 0, longitude: 179.9999, altitude: 100, horizontalError: 0.02,
      verticalError: 0.04))
  return try #require(
    GlobeTie(origin: origin, spinOrigin: XYZ(0, 1, 0), heading: angle, headingError: 0.002))
}

@Test func globeAndSpinAtDateLine() throws {
  let tie = try tieFixture()
  let p = XYZ(50, 3, -30)
  let coord = try #require(tie.globe(position: p, time: 1, error: 0.03))
  #expect(coord.longitude < 0 && coord.latitude > 0)
  #expect(abs(coord.altitude - 102) < 0.001)
  let back = try #require(tie.locate(coord))
  #expect(distance(back.position - p) < 0.00001)
  #expect(back.horizontalError > 0.1)
  let east = try tieFixture(.pi / 2)
  let local = try #require(east.locate(coord))
  #expect(distance(local.position - XYZ(-30, 3, -50)) < 0.00001)
  #expect(east.globe(position: XYZ(repeating: .nan), time: 0, error: 0) == nil)
  #expect(GlobeTie(origin: tie.origin, spinOrigin: .zero, heading: .nan, headingError: 0) == nil)
  #expect(
    GPSMeasurement(
      time: 0, latitude: 91, longitude: 0, altitude: 0, horizontalError: 1, verticalError: 1) == nil
  )
  #expect(
    GPSMeasurement(
      time: 0, latitude: 0, longitude: 0, altitude: 0, horizontalError: 0, verticalError: .nan)
      == nil)
}

@Test func staleJumpingAndReorderedGPS() throws {
  let tie = try tieFixture()
  var stream = GPSStream()
  func fix(_ t: Double, _ x: Double) throws -> GPSMeasurement {
    try #require(tie.globe(position: XYZ(x, 1, 0), time: t, error: 0.2))
  }
  stream.observe(try fix(1, 0))
  stream.observe(try fix(1.1, 0.03))
  stream.observe(try fix(1.05, 3))
  #expect(stream.take(at: 1.12, tie: tie) != nil)
  #expect(stream.take(at: 1.13, tie: tie) == nil)
  stream.observe(try fix(1.2, 12))
  #expect(stream.take(at: 1.2, tie: tie) == nil)
  stream.observe(try fix(1.3, 12))
  #expect(stream.take(at: 1.3, tie: tie)?.correction(from: .zero, error: 0.1) == .zero)
  stream.observe(try fix(1.4, 12))
  #expect(stream.take(at: 2, tie: tie) == nil)
  let a = SpinPosition(position: XYZ(0.1, 0, 0), horizontalError: 0.03, verticalError: 0.1)
  let b = SpinPosition(position: a.position, horizontalError: 1, verticalError: 1)
  let dx = a.correction(from: .zero, error: 0.05).x
  #expect(dx > 0 && dx <= 0.02 && b.correction(from: .zero, error: 0.05).x < dx)
}

@Test func gpsCannotAcquireOrPreserveLock() async throws {
  let tie = try tieFixture()
  let tracker = DroneTracker(globeTie: tie)
  let view = Room.view(Room.pose(), 1)
  try await tracker.begin(scan: Room.scan([view]), profile: Room.profile)
  for i in 1...5 {
    let t = Double(i) * 0.1
    let fix = try #require(tie.globe(position: XYZ(0.01, 1.3, 0), time: t, error: 0.03))
    await tracker.observeGPS(fix)
    var image = view.picture
    image.time = t
    if i != 3 { image.luma = Array(repeating: 30, count: image.luma.count) }
    let result = await tracker.track(image, telemetry: nil)
    #expect(result.usableLock == (i == 3))
    if i != 3 { #expect(result.body == nil) }
  }
}
