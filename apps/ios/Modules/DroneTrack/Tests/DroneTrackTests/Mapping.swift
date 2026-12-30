import DroneKit
import Foundation
import Testing

@testable import DroneTrack

@Test func lastSliceCanVetoAGoodMatch() async throws {
  let tracker = DroneTracker()
  let key = Room.view(Room.pose(), 0)
  var twin = key
  twin.depth.camera.position.x += 6
  let keys = Array(repeating: key, count: 19) + [twin]
  try await tracker.begin(scan: Room.scan(keys), profile: Room.profile)
  for i in 0..<9 {
    let frame = Room.view(Room.pose(0.005 * Double(i)), Double(i) * 0.1).picture
    let value = await tracker.track(frame, telemetry: nil)
    #expect(value.state == .searching && !value.usableLock && value.camera == nil)
  }
}

@Test func freshImageRequiredAfterSlicedSearch() async throws {
  let tracker = DroneTracker()
  let key = Room.view(Room.pose(), 0)
  try await tracker.begin(scan: Room.scan(Array(repeating: key, count: 19)), profile: Room.profile)
  let start = await tracker.track(key.picture, telemetry: nil)
  #expect(!start.usableLock)
  var locked = false
  for i in 1...5 {
    let t = Double(i) * 0.1
    let frame = Room.view(Room.pose(0.01 * Double(i)), t).picture
    let pose = await tracker.track(frame, telemetry: nil)
    if pose.usableLock {
      locked = true
      #expect(pose.time == t)
      let body = try #require(pose.body)
      #expect(abs(body.position.x - 0.01 * Double(i)) < 0.02)
    }
  }
  #expect(locked)
}

@Test func chainBeyondTheFirstView() async throws {
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  var locks = 0
  var mapped = 0
  var observed = 0
  // Fly past the front panel and look directly at the previously unseen
  // rear wall. Return along the same arc to close on the original image.
  for i in 0...140 {
    let t = Double(i) * 0.1
    let s = min(t, 14 - t)
    let yaw = min(.pi, 0.8 * s)
    let z = -0.3 * s
    let view = Room.view(Room.pose(0, z, yaw: -yaw), t)
    let speed = i < 70 ? -0.3 : 0.3
    let info = Telemetry(
      receivedAt: t, flight: .flying, height: 1.3,
      velocity: XYZ(speed * sin(yaw), 0, speed * cos(yaw)), attitude: XYZ(0, yaw + 0.47, 0),
      gimbalPitch: 0)
    let result = await tracker.track(view.picture, telemetry: info)
    let stats = try #require(await tracker.mapStats)
    if s > 4.2 {
      #expect(stats.anchored == 0)
      observed += 1
      if stats.metric >= 15 { mapped += 1 }
      if result.usableLock { locks += 1 }
    }
    if result.usableLock {
      let body = try #require(result.body)
      #expect(distance(body.position - view.depth.camera.position) < 0.2)
    }
  }
  let stats = try #require(await tracker.mapStats)
  #expect(stats.keyframes > 4 && stats.keyframes <= 96)
  #expect(stats.loops > 0)
  #expect(mapped > observed / 3)
  #expect(locks > observed / 2)
}
