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
