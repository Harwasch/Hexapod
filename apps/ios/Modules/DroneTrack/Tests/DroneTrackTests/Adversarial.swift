import DroneKit
import DroneTrack
import Foundation
import Testing

@Test func repeatedTextureCannotLocalize() async throws {
  // A tile is small enough to recur dozens of times in a single image.
  var key = Room.view(Room.pose(), 0)
  let source = key.picture.luma
  for i in source.indices {
    key.picture.luma[i] = source[(i / 480 % 32) * 480 + i % 480 % 32]
  }
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let result = await tracker.track(key.picture, telemetry: nil)
  #expect(result.state == .searching)
}

@Test func mildRollingShutterAndSmear() async throws {
  try await checkSmear(DroneTracker())
}

private func checkSmear(_ tracker: isolated DroneTracker) throws {
  let key = Room.view(Room.pose(), 0)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let start = tracker.track(key.picture, telemetry: nil)
  let pose = Room.pose(0.02, yaw: 0.01)
  var frame = Room.view(pose, 0.05).picture
  let src = frame.luma
  for y in 0..<270 {
    for x in 2..<478 {
      let j = y * 480 + x + (y / 90 - 1)
      frame.luma[y * 480 + x] = UInt8((Int(src[j - 1]) + 2 * Int(src[j]) + Int(src[j + 1])) / 4)
    }
  }
  let shaken = tracker.track(frame, telemetry: nil)
  let camera = try #require(shaken.camera)
  #expect(distance(camera.position - pose.position) < 0.05)
  #expect(shaken.confidence < start.confidence)
  frame.time = 0.1
  for y in 0..<270 {
    var sum = 0
    for x in 0..<480 {
      sum += Int(src[y * 480 + x])
      if x >= 39 { sum -= Int(src[y * 480 + x - 39]) }
      frame.luma[y * 480 + x] = UInt8(sum / min(39, x + 1))
    }
  }
  #expect(tracker.track(frame, telemetry: nil).confidence < 0.5)
}

@Test func movingForegroundReducesTrust() async throws {
  let tracker = DroneTracker()
  let key = Room.view(Room.pose(), 0)
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let start = await tracker.track(key.picture, telemetry: nil)
  var frame = Room.view(Room.pose(0.01), 0.04).picture
  let foreground = Room.view(Room.pose(0.8), 0.04).picture
  for y in 30..<270 {
    let region = (480 * y + 148)..<(480 * y + 332)
    frame.luma[region] = foreground.luma[region]
  }
  let result = await tracker.track(frame, telemetry: nil)
  #expect(result.confidence < start.confidence)
  if let p = result.camera { #expect(distance(p.position - Room.pose(0.01).position) < 0.05) }
}

@Test func uncalibratedPreviewCannotAuthorizeMotion() async throws {
  let key = Room.view(Room.pose(), 0)
  let tracker = DroneTracker()
  var profile = Room.profile
  profile.lens.calibrated = false
  try await tracker.begin(scan: Room.scan([key]), profile: profile)
  let result = await tracker.track(key.picture, telemetry: nil)
  #expect(result.confidence == 0)
  #expect(result.state != .locked)
  #expect(await tracker.takeDepth() == nil)
}

@Test func spinAndLiveCanHaveDifferentSampling() async throws {
  let tracker = DroneTracker()
  let key = Room.view(Room.pose(), 0, width: 960)
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let view = Room.view(Room.pose(0.06), 1)
  let result = await tracker.track(view.picture, telemetry: nil)
  let pose = try #require(result.camera)
  #expect(distance(pose.position - view.depth.camera.position) < 0.05)
}

@Test func turnAloneCannotMeasureRange() async throws {
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  var successes = 0
  for i in 0...16 {
    let f = Room.view(Room.pose(yaw: 0.01 * Double(i)), Double(i) / 12).picture
    let pose = await tracker.track(
      f,
      telemetry: Telemetry(
        receivedAt: f.time, flight: .flying,
        height: 30, velocity: [2, 0, 0], gimbalPitch: -1.3))
    if let body = pose.body {
      #expect(distance(body.position - Room.pose().position) < 0.05)
      #expect(body == pose.camera)
      successes += 1
    }
    #expect(await tracker.takeDepth() == nil)
  }
  #expect(successes >= 15)
}
