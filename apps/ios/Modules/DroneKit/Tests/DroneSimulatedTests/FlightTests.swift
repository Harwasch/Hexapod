import DroneKit
import DroneSimulated
import Testing

@Test func lagLossAndLanding() async throws {
  let drone = SimulatedDrone()
  await #expect(throws: DroneFailure.notConnected) { try await drone.takeOff() }
  _ = await drone.connect()
  #expect(drone.profile.simulated)
  let early = await drone.advance(by: 0.06)
  #expect(early.video == nil)
  try await drone.takeOff()
  await #expect(throws: DroneFailure.self) { try await drone.disconnect() }
  let hover = await drone.advance(by: 3)
  #expect(hover.flight == .flying)
  #expect(hover.now - hover.video!.time >= 0.1)
  await drone.setSticks(.init(right: 1, up: 0, forward: 0, turn: 0))
  #expect(await drone.advance().truth.velocity.x < 0.3)
  let stopped = await drone.advance(by: 1.5)
  #expect(stopped.truth.body.position.x > 0.16)
  #expect(stopped.truth.velocity.x < 0.05)
  await drone.inject(.lostLink)
  await #expect(throws: DroneFailure.notConnected) { try await drone.land() }
  let down = await drone.advance(by: 6)
  #expect(down.flight == .grounded && !down.contact)
  #expect(down.telemetry == stopped.telemetry)
}

@Test func frozenAndIgnored() async throws {
  let drone = SimulatedDrone()
  _ = await drone.connect()
  let frames = await drone.frames()
  try await drone.takeOff()
  let first = await drone.advance(by: 0.15)
  var it = frames.makeAsyncIterator()
  #expect(await it.next()?.time == first.video?.time)
  await drone.inject(.frozenVideo)
  await drone.inject(.ignoredLand)
  try await drone.land()
  let stuck = await drone.advance(by: 4)
  #expect(stuck.flight == .flying && stuck.video?.time == first.video?.time)
  try await drone.forceLand()
  #expect(await drone.advance(by: 5).flight == .grounded)
  try await drone.disconnect()
}

@Test func collisionIsReportedEvenBetweenFrames() async throws {
  let drone = SimulatedDrone()
  _ = await drone.connect()
  try await drone.takeOff()
  _ = await drone.advance(by: 3)
  for _ in 0..<30 {
    await drone.setSticks(.init(right: 0, up: 0, forward: 1, turn: 0))
    _ = await drone.advance(by: 0.15)
  }
  #expect(await drone.state().contact)
}

@Test func simulatedFullStickMatchesCruiseCalibration() async throws {
  let drone = SimulatedDrone()
  _ = await drone.connect()
  try await drone.takeOff()
  _ = await drone.advance(by: 3)
  for _ in 0..<15 {
    await drone.setSticks(.init(right: 1, up: 0, forward: 0, turn: 0))
    _ = await drone.advance(by: 0.08)
  }
  let velocity = await drone.state().truth.velocity.x
  #expect(abs(velocity - drone.profile.speedCap) < 0.1)
  #expect(velocity > 2.8)
}

@Test func simulationTruthDoesNotOverwriteTheGuardProfile() {
  #expect(Trial.record.sha256.count == 64)
  #expect(SimulatedWorld.profile.flightSeconds == 720)
  #expect(SimulatedWorld.profile.wind == 0.45)
  if Trial.record.overrides.isEmpty {
    #expect(Trial.value("velocity_tau") == 0.16)
    #expect(Trial.value("climb_draught") == 0)
    #expect(Trial.value("brake") == 0)
  }
}
