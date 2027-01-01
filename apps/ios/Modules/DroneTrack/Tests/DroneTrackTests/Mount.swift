import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

private func tiltedView(_ angle: Double, _ pitch: Double, _ time: Double) -> SpinScan.Keyframe {
  let p = SIMD3<Double>(sin(angle) * cos(pitch), sin(pitch), -cos(angle) * cos(pitch)) * 0.1
  return SimulatedWorld().render(
    camera: SimulatedWorld.pose(at: p + [0, 1.3, 0], yaw: angle, pitch: pitch), time: time,
    rgb: false)
}

@Test func turningDoesNotMoveBodyCentre() async throws {
  let tracker = DroneTracker(cameraOffset: .init(0, 0, -0.1))
  let views = (0...5).map {
    tiltedView(0.07 * Double($0), -0.32 + Double($0) * 0.03, 0.1 * Double($0))
  }
  try await tracker.begin(scan: Room.scan(views), profile: SimulatedWorld.profile)
  for (i, v) in views.enumerated() {
    let t = Telemetry(
      receivedAt: v.picture.time, flight: .flying, height: 1.3, velocity: .zero, attitude: .zero,
      gimbalPitch: -0.32 + Double(i) * 0.03)
    let result = await tracker.track(v.picture, telemetry: t)
    let body = try #require(result.body)
    let camera = try #require(result.camera)
    #expect(distance(body.position - [0, 1.3, 0]) < 0.025)
    #expect(distance(camera.position - v.depth.camera.position) < 0.025)
    #expect(distance(result.velocity ?? .zero) < 0.15)
  }
}

@Test func invalidLeverArm() async {
  let tracker = DroneTracker(cameraOffset: .init(.nan, 0, 0))
  await #expect(throws: DroneFailure.self) {
    try await tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  }
}

@Test func aLostFrameCannotAuthorizeATeleport() async throws {
  try await checkALostFrameCannotAuthorizeATeleport(DroneTracker())
}

// Telemetry outgrew the async frame that the compiler reserves here.
private func checkALostFrameCannotAuthorizeATeleport(_ tracker: isolated DroneTracker) throws {
  let near = Room.view(Room.pose(), 0)
  var other = SimulatedWorld().render(camera: Room.pose(), time: 0, rgb: false)
  other.depth.camera.position.x += 4
  try tracker.begin(scan: Room.scan([near, other]), profile: Room.profile)
  let start = tracker.track(near.picture, telemetry: nil)
  #expect(start.state == .locked)
  var blank = near.picture
  blank.time = 0.05
  blank.luma = Array(repeating: 100, count: blank.luma.count)
  #expect(tracker.track(blank, telemetry: nil).state == .lost)
  var fake = other.picture
  fake.time = 0.1
  var packet = Telemetry(
    receivedAt: fake.time, flight: .flying, velocity: .zero,
    attitude: .zero, gimbalPitch: 0)
  let result = tracker.track(fake, telemetry: packet)
  #expect(result.state == .lost && result.body == nil)
  var correct = near.picture
  correct.time = 0.15
  packet.receivedAt = correct.time
  #expect(tracker.track(correct, telemetry: packet).state == .locked)
}

@Test func similarRoomsRequireMoreTurn() async throws {
  // Repeated surfaces with different illumination and one replaced panel.
  try await checkSimilarRoomsRequireMoreTurn(DroneTracker())
}

// Keep SIMD-heavy test locals in a synchronous stack frame.
private func checkSimilarRoomsRequireMoreTurn(_ tracker: isolated DroneTracker) throws {
  let near = Room.view(Room.pose(), 0)
  var other = near
  other.depth.camera.position.x += 6
  other.picture.luma = near.picture.luma.enumerated().map { i, v in
    i % 480 < 85 ? 110 : UInt8(Int(v) * 4 / 5)
  }
  let unique = Room.view(Room.pose(yaw: 1.57), 1)
  try tracker.begin(scan: Room.scan([near, other, unique]), profile: Room.profile)
  for i in 0..<4 {
    let frame = Room.view(Room.pose(0.01 * Double(i)), 0.1 * Double(i)).picture
    let result = tracker.track(frame, telemetry: nil)
    #expect(result.state == .searching && result.camera == nil)
  }
  #expect(tracker.track(unique.picture, telemetry: nil).state == .locked)
}

@Test func blackoutDoesNotEraseTheRoom() async throws {
  try await checkBlackoutDoesNotEraseTheRoom(DroneTracker())
}

// Keep SIMD-heavy test locals in a synchronous stack frame.
private func checkBlackoutDoesNotEraseTheRoom(_ tracker: isolated DroneTracker) throws {
  let local = Room.view(Room.pose(), 0)
  var distant = SimulatedWorld().render(camera: Room.pose(), time: 0, rgb: false)
  distant.depth.camera.position.x += 4
  try tracker.begin(scan: Room.scan([local, distant]), profile: Room.profile)
  for i in 0...42 {
    let time = Double(i) * 0.1
    let telemetry = Telemetry(
      receivedAt: time, flight: .flying, height: 1.33, velocity: [0.004, 0, -0.012],
      attitude: [0, 1.4 + time * 0.002, 0], gimbalPitch: 0)
    var frame = i == 41 ? distant.picture : local.picture
    frame.time = time
    if (1...40).contains(i) {
      frame.luma = Array(repeating: 10, count: frame.luma.count)
    }
    if i == 42 {
      // A single glimpse after four seconds of darkness must not
      // publish. Supply two more real exposures before the original
      // recovery deadline. The distant impostor cannot count as one.
      for j in 1...2 {
        let t = time - Double(3 - j) / 30
        var reading = telemetry
        reading.receivedAt = t
        let picture = Room.view(Room.pose(0.0015 * Double(3 - j)), t).picture
        let proposal = tracker.track(picture, telemetry: reading)
        #expect(proposal.state == .lost && proposal.body == nil)
      }
    }
    let value = tracker.track(frame, telemetry: telemetry)
    if (1...41).contains(i) {
      #expect(value.state == .lost && value.body == nil)
    } else {
      #expect(value.state == .locked)
    }
  }
}
