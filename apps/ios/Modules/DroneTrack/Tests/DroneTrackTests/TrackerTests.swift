import DroneKit
import Foundation
import Testing

@testable import DroneTrack

@Test func registration() async throws {
  try await checkRegistration(DroneTracker())
}

private func checkRegistration(_ tracker: isolated DroneTracker) throws {
  let key = Room.view(Room.pose(), 0)
  try tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let truth = Room.pose(0.12, -0.04, yaw: 0.04)
  let live = Room.view(truth, 1)
  let result = tracker.track(live.picture, telemetry: nil)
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

@Test func parallaxRequiredAndConsumedOnce() async throws {
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  var maps = 0
  for i in 0...25 {
    let view = Room.view(Room.pose(Double(i) * 0.03), Double(i) / 12)
    let estimate = await tracker.track(view.picture, telemetry: nil)
    if let map = await tracker.takeDepth() {
      #expect(map.positionBound == estimate.positionBound(age: 0))
      maps += 1
      #expect(i > 3)
      #expect(map.time == view.picture.time)
      #expect(map.metres.contains(0))
      #expect(map.relativeError > 0 && map.relativeError < 0.2)
      #expect(await tracker.takeDepth() == nil)
      var residuals = [Double]()
      for (j, d) in map.metres.enumerated() where d > 0 {
        let col = (2 * (j % map.width) + 1) * view.depth.width / (2 * map.width)
        let row = (2 * (j / map.width) + 1) * view.depth.height / (2 * map.height)
        let z = view.depth.metres[row * view.depth.width + col]
        residuals.append(Double(abs(z - d) / z))
      }
      #expect(residuals.count >= 16)
      #expect(residuals.sorted()[residuals.count / 2] < map.relativeError)
    }
  }
  #expect(maps >= 2 && maps <= 6)
}

@Test func hostileInputCannotCarryALock() async throws {
  let key = Room.view(Room.pose(), 0)
  let tracker = DroneTracker()
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let poison = Telemetry(
    receivedAt: 0, flight: .flying, height: .nan, velocity: [.infinity, 0, 0],
    attitude: [.nan, .nan, .nan], gimbalPitch: .infinity)
  let first = await tracker.track(key.picture, telemetry: poison)
  #expect(first.state == .locked && first.body == first.camera)
  var f = Room.view(Room.pose(0.01), 0.1).picture
  let stale = Telemetry(
    receivedAt: -1, flight: .flying, height: 1.39, velocity: [1, 1, 1], gimbalPitch: -0.25)
  let second = await tracker.track(f, telemetry: stale)
  #expect(second.body == second.camera && second.velocity != nil)
  f.time = .nan
  #expect(await tracker.track(f, telemetry: nil).state == .lost)
  f.time = 1
  f.width = .max
  #expect(await tracker.track(f, telemetry: nil).camera == nil)
  f.width = 480
  f.lens.fx = .nan
  #expect(await tracker.track(f, telemetry: nil).camera == nil)
  f.lens = Room.lens
  f.luma.removeLast()
  #expect(await tracker.track(f, telemetry: nil).camera == nil)
  var broken = key
  broken.depth.metres = broken.depth.metres.map { _ in .nan }
  await #expect(throws: DroneFailure.self) {
    try await tracker.begin(scan: Room.scan([broken]), profile: Room.profile)
  }
  #expect(await tracker.track(key.picture, telemetry: nil).camera == nil)
}

private func verifyGimbal(_ result: PoseEstimate) throws {
  let body = try #require(result.body)
  let camera = try #require(result.camera)
  #expect(abs(body.rotation.x) < 0.01)
  #expect(abs(camera.rotation.x - sin(-0.3)) < 0.01)
  #expect(result.state == .locked)
}

// Keep SIMD construction outside the Swift 6.2 Linux async task frame.
@inline(never)
private func pitchedKey(_ tilt: Double) -> SpinScan.Keyframe {
  var key = Room.view(Room.pose(), 0)
  key.depth.camera.rotation = SIMD4(sin(tilt / 2), 0, 0, cos(tilt / 2))
  return key
}

@Test func gimbalIsNotBodyPitch() async throws {
  let tracker = DroneTracker()
  let key = pitchedKey(-0.6)
  try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
  let telemetry = Telemetry(receivedAt: 0, flight: .flying, attitude: .zero, gimbalPitch: -0.6)
  let result = await tracker.track(key.picture, telemetry: telemetry)
  try verifyGimbal(result)
}

@Test func contradictoryReadingIsEquivalentToMissingSpeed() async throws {
  let key = Room.view(Room.pose(), 0)
  let view = Room.view(Room.pose(0.01), 0.1)
  func measure(_ velocity: XYZ?) async throws -> PoseEstimate {
    let tracker = DroneTracker()
    try await tracker.begin(scan: Room.scan([key]), profile: Room.profile)
    _ = await tracker.track(key.picture, telemetry: nil)
    return await tracker.track(
      view.picture,
      telemetry: Telemetry(receivedAt: 0.1, flight: .flying, velocity: velocity))
  }
  let baseline = try await measure(nil)
  let conflict = try await measure(XYZ(-1, 0, 0))
  #expect(baseline.usableLock && conflict.usableLock)
  #expect(conflict.velocityError == baseline.velocityError)
  #expect(conflict.error == baseline.error)
  #expect(conflict.velocity == baseline.velocity && conflict.body == baseline.body)
}

@Test func stuckVelocityNeedsThreeIndependentConfirmations() {
  var gate = VelocityGate()
  func accept(_ v: XYZ, optical: XYZ?, fixed: Bool) -> Bool {
    gate.observe(v, optical: optical, fixed: fixed)
  }
  let v = XYZ(0.3, 0, 0)
  #expect(!accept(.zero, optical: v, fixed: true))
  #expect(!accept(.zero, optical: nil, fixed: false))
  for _ in 0..<4 { #expect(!accept(v, optical: v, fixed: false)) }
  #expect(!accept(v, optical: v, fixed: true))
  #expect(!accept(v, optical: v, fixed: true))
  #expect(accept(v, optical: v, fixed: true))
}
