import DroneKit
import DroneTrack
import Foundation
import Testing

// A sustained loss invalidates continuity. A single plausible exposure
// (even delivered twice) must not give the aircraft a new position.
@Test func stationaryRecoveryNeedsFreshAgreement() async throws {
  try await checkFreshAgreement(DroneTracker())
}

private func checkFreshAgreement(_ tracker: isolated DroneTracker) throws {
  let key = Room.view(Room.pose(), 0)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  #expect(tracker.track(key.picture, telemetry: nil).usableLock)
  var wall = key.picture
  wall.luma = .init(repeating: 145, count: wall.luma.count)
  for i in 1...10 {
    wall.time = Double(i) / 10
    #expect(tracker.track(wall, telemetry: nil).body == nil)
  }
  var once = Room.view(Room.pose(0.04), 1.1).picture
  for i in 11...14 {
    once.time = Double(i) / 10
    #expect(tracker.track(once, telemetry: nil).body == nil)
  }
  var recovered = false
  for i in 15...25 {
    let truth = Room.pose(0.039 + Double(i - 15) * 0.0007)
    let live = Room.view(truth, Double(i) / 10)
    let result = tracker.track(live.picture, telemetry: nil)
    if i < 17 { #expect(!result.usableLock) }
    if result.usableLock {
      let p = try #require(result.body)
      let d = p.position - truth.position
      #expect(sqrt((d * d).sum()) <= result.positionBound(age: 0))
      recovered = true
    }
  }
  #expect(recovered)
}

@Test func ambiguousReturnCannotOverrideLoss() async throws {
  let tracker = DroneTracker()
  let first = Room.view(Room.pose(yaw: 1.7), 0)
  let other = Room.view(Room.pose(), 0.25)
  var twin = other
  twin.depth.camera.position.x += 2
  // Put the twin in the last search slice, after the true view.
  let keys = [first] + Array(repeating: other, count: 18) + [twin]
  try await tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  var seen = false
  for i in 1...10 {
    let picture = Room.view(Room.pose(Double(i) * 0.002, yaw: 1.7), Double(i) / 10).picture
    let result = await tracker.track(picture, telemetry: nil)
    if result.usableLock { seen = true }
  }
  try #require(seen)
  for i in 11...50 {
    var picture = Room.view(Room.pose(Double(i % 5) * 0.002), Double(i) / 10).picture
    if i <= 20 { picture.luma = .init(repeating: 8, count: picture.luma.count) }
    if i > 40 {
      let src = picture.luma
      for j in src.indices { picture.luma[j] = src[(j / 480 % 32) * 480 + j % 32] }
    }
    #expect(await tracker.track(picture, telemetry: nil).body == nil)
    #expect(await tracker.takeDepth() == nil)
  }
}

// The prediction may survive a stream of dark frames. Neither a fresh
// compass packet nor accumulating identical matches can resolve a twin.
@Test(arguments: [0.0, Double.pi]) func stationaryTwinsAfterDarkness(yaw: Double) async throws {
  try await checkTwins(DroneTracker(), yaw)
}

private func checkTwins(_ tracker: isolated DroneTracker, _ yaw: Double) throws {
  let initial = Room.view(Room.pose(yaw: 1.7), 0)
  let end = Room.view(Room.pose(), 0.3)
  var second = end
  second.depth.camera = Room.pose(1.0, yaw: yaw)
  try tracker.begin(scan: Room.scan([initial, end, second]), profile: Room.profile)
  var trusted = false
  for i in 0...68 {
    let t = Double(i) * 0.1 + 1
    let u = Double(min(20, max(0, i - 8))) / 20
    var packet = Telemetry(
      receivedAt: t - 0.04, flight: .flying, height: 1.3, velocity: .zero,
      attitude: [0, 1.7 * (1 - u), 0], gimbalPitch: 0)
    packet.sourceOrder = UInt64(i + 1)
    var picture = i < 8 ? initial.picture : end.picture
    if i < 8 || (29...48).contains(i) {
      picture = Room.view(Room.pose(Double(i % 4) * 0.001, yaw: i < 8 ? 1.7 : 0), t).picture
    } else {
      picture.luma = Array(repeating: i < 29 ? 8 : UInt8(120 + i % 3), count: picture.luma.count)
    }
    picture.time = t
    let result = tracker.track(picture, telemetry: packet)
    let depth = tracker.takeDepth()
    if i < 8 {
      trusted = trusted || result.usableLock
    } else {
      #expect(!result.usableLock)
      #expect(depth == nil)
    }
  }
  #expect(trusted)
}
