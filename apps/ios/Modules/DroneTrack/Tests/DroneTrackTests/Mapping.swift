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

// Two foreground walls 3 m away frame an opening onto a distant surface.
// Only the test scorer knows whether that opening faces texture or blank sky.
private func opening(_ index: Int, sky: Bool, range: Double) -> SpinScan.Keyframe {
  let x = Double(index) * (range > 22 ? 0.07 : 0.05)
  let w = 480
  var luma = [UInt8](repeating: 0, count: w * 270)
  var depth = [Float](repeating: 0, count: w * 270)
  for i in luma.indices {
    let u = (Double(i % w) - 239.5) / 312
    let v = (Double(i / w) - 134.5) / 312
    let near = abs(x + u * 3 - 0.5) > 0.87
    if !near && sky {
      luma[i] = 215
      continue
    }
    let z = near ? 3.0 : range
    let a = Int(floor((u + x / z) * 80))
    let b = Int(floor(v * 80))
    let bits =
      UInt32(truncatingIfNeeded: a) &* 2_654_435_769 ^ UInt32(truncatingIfNeeded: b)
      &* 2_246_822_519
    let tone = (bits ^ (bits >> 16)) &* 3_266_489_917
    luma[i] = 55 + UInt8(tone >> 25)
    if near { depth[i] = 3 }
  }
  let t = Double(index) * 0.1
  return .init(
    picture: .init(time: t, width: w, height: 270, luma: luma, lens: Room.lens),
    depth: .init(
      time: t, width: w, height: 270, metres: depth, lens: Room.lens, camera: Room.pose(x),
      relativeError: 0))
}

@Test func distantStereoAndUnobservedSky() async throws {
  try await verifyOpening(DroneTracker(), sky: false)
  try await verifyOpening(DroneTracker(), sky: true)
  try await verifyOpening(DroneTracker(), sky: false, range: 32)
}

private func verifyOpening(_ tracker: isolated DroneTracker, sky: Bool, range: Double = 22) throws {
  try tracker.begin(scan: Room.scan([opening(0, sky: sky, range: range)]), profile: Room.profile)
  var maps = 0
  var distant = [Double]()
  var claims = [Double]()
  for i in 0...26 {
    let view = opening(i, sky: sky, range: range)
    _ = tracker.track(view.picture, telemetry: nil)
    guard let depth = tracker.takeDepth() else { continue }
    maps += 1
    for (j, value) in depth.metres.enumerated() where value > 0 {
      let u = ((Double(j % depth.width) + 0.5) / Double(depth.width) - 0.5) / Room.lens.fx
      if abs(view.depth.camera.position.x + u * 3 - 0.5) < 0.76 {
        distant.append(abs(Double(value) / range - 1))
        claims.append(depth.relativeError)
      }
    }
  }
  #expect(maps > 0)
  if sky {
    #expect(distant.isEmpty)
  } else {
    print("withheld range", range, "m, measurements", distant.count)
    #expect(distant.count >= 16)
    let log = FlightLog()
    #expect(log.percentile(distant, 0.5) < log.percentile(claims, 0.5))
  }
}

@Test func repeatedSweepsWithHeadingStillRejectTwins() async throws {
  let tracker = DroneTracker()
  let key = Room.view(Room.pose(), 0)
  var twin = key
  twin.depth.camera.position.x += 6
  try await tracker.begin(
    scan: Room.scan(Array(repeating: key, count: 19) + [twin]), profile: Room.profile)
  for i in 0..<12 {
    let time = Double(i) * 0.1
    let yaw = time * 0.08
    let frame = Room.view(Room.pose(yaw: -yaw), time).picture
    let info = Telemetry(
      receivedAt: time, flight: .flying, height: 1.3,
      velocity: .zero, attitude: XYZ(0, yaw + 0.47, 0), gimbalPitch: 0)
    let value = await tracker.track(frame, telemetry: info)
    #expect(value.state == .searching && !value.usableLock && value.camera == nil)
  }
}
