import DroneKit
import DroneTrack
import Testing

@Test func registration() async throws {
  let tracker: any DroneTracking = DroneTracker()
  let key = Room.view(Room.pose(), 0)
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let truth = Room.pose(0.12, -0.04, yaw: 0.04)
  let live = Room.view(truth, 1)
  let result = await tracker.track(live.picture, telemetry: nil)
  let camera = try #require(result.camera)
  let delta = camera.position - truth.position
  #expect((delta * delta).sum() < 0.05 * 0.05)
  #expect(result.state == .locked)
}

@Test func refusesTwins() async throws {
  let tracker = DroneTracker()
  let key = Room.view(Room.pose(), 0)
  var twin = key
  twin.depth.camera = Room.pose(5)
  try await tracker.begin(scan: Room.scan([twin, key]), profile: Room.profile)
  let result = await tracker.track(Room.view(Room.pose(0.05), 1).picture, telemetry: nil)
  #expect(result.state == .searching)
  #expect(result.body == nil)
}

@Test func rejectsReflections() async throws {
  var reflected = Room.view(Room.pose(), 0)
  let key = reflected
  for y in 0..<270 {
    let segment = (y * 480)..<(y * 480 + 480)
    reflected.picture.luma[segment].reverse()
    reflected.depth.metres[segment].reverse()
  }
  reflected.depth.camera = Room.pose(4)
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([key, reflected]), profile: Room.profile)
  let result = await tracker.track(Room.view(Room.pose(0.03), 1).picture, telemetry: nil)
  #expect(result.state == .searching)
  #expect(result.camera == nil)
}

@Test func lossAndReturn() async throws {
  let key = Room.view(Room.pose(), 0)
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  var f = key.picture
  f.time = 1
  #expect(await tracker.track(f, telemetry: nil).state == .locked)
  f.time = 1.05
  #expect(await tracker.track(f, telemetry: nil).state == .lost)
  f = Room.view(Room.pose(0.02), 1.1).picture
  #expect(await tracker.track(f, telemetry: nil).state == .locked)
  let old = await tracker.track(key.picture, telemetry: nil)
  #expect(old.state == .lost && old.body == nil)
  f.time = 1.2
  f.luma = f.luma.map { $0 / 8 }
  #expect(await tracker.track(f, telemetry: nil).confidence == 0)
  f.time = 1.3
  f.luma = .init(repeating: 190, count: 480 * 270)
  #expect(await tracker.track(f, telemetry: nil).state == .lost)
  f = Room.view(Room.pose(0.08), 1.4).picture
  #expect(await tracker.track(f, telemetry: nil).state == .locked)
}
