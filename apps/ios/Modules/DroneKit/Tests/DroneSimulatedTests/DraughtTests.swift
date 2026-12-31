import DroneKit
import DroneSimulated
import Foundation
import Testing

@Test func doorwayIsCalmUntilTheChosenTickAndOnlyExposesTheOpening() throws {
  let room = SimulatedWorld(home: 1)
  let door = try #require(room.doorway)
  var run = try room.withDoorwayDraught(startingAt: 3)
  #expect(run.doorwayDraught(at: door, time: 3.0.nextDown) == .zero)
  #expect(run.doorwayDraught(at: door, time: 3) == [0.45, 0, 0])
  #expect(run.doorwayDraught(at: door, time: .nan) == .zero)
  for offset in [SIMD3(0, 0, 0.001), SIMD3(0, 0, -0.13), SIMD3(0.74, 0, 0), SIMD3(0, 1.25, 0)] {
    #expect(run.doorwayDraught(at: door + offset, time: 4) == .zero)
  }
  run.closeDoor()
  #expect(run.doorwayDraught(at: door, time: 4) == .zero)
  #expect(throws: DroneFailure.self) { try run.withDoorwayDraught(startingAt: 4) }
  #expect(throws: DroneFailure.self) {
    try SimulatedWorld(home: 0).withDoorwayDraught(startingAt: 4)
  }
  for bad in [-1.0, .nan, .infinity] {
    #expect(throws: DroneFailure.self) { try room.withDoorwayDraught(startingAt: bad) }
    #expect(throws: DroneFailure.self) {
      try room.withDoorwayDraught(startingAt: 0, velocity: [0, bad, 0.45])
    }
  }
  #expect(throws: DroneFailure.self) {
    try room.withDoorwayDraught(startingAt: 0, velocity: [0.4, 0, 0.3])
  }
}

@Test func doorwayJetActuallyMovesTheAircraft() async throws {
  let room = SimulatedWorld(home: 1)
  let door = try #require(room.doorway)
  let scene = try room.launching(at: [door.x, door.z - 0.06]).withDoorwayDraught(startingAt: 4)
  let drone = SimulatedDrone(world: scene)
  _ = await drone.connect()
  try await drone.takeOff()
  let before = await drone.advance(by: 4)
  #expect(before.flight == .flying)
  #expect(before.truth.velocity.x == 0 && before.truth.velocity.z == 0)
  let after = await drone.advance(by: 0.35)
  #expect(after.truth.velocity.x > 0.3 && after.truth.velocity.x <= 0.45)
  #expect(after.truth.body.position.x > door.x + 0.05)
}

@Test func assumedWashGrowsTowardsSurfacesAndDoesNotStackAtACorner() {
  let hall = SimulatedWorld(site: .factory)
  #expect(hall.rotorWash(at: [0, 1, 0]) == .zero)
  #expect(hall.rotorWash(at: [0, 0.47, 0]) == .zero)
  let low = hall.rotorWash(at: [0, 0.10, 0])
  #expect(low.y > hall.rotorWash(at: [0, 0.30, 0]).y)
  #expect(abs(low.y - 0.0925) < 1e-10)
  let corner = hall.rotorWash(at: [-54.82, 0.10, -32.82])
  #expect(corner.min() > 0)
  #expect((corner * corner).sum() <= 0.12 * 0.12)
  #expect(hall.rotorWash(at: [0, 5.95, 0]).y < 0)
  let hill = SimulatedWorld(site: .property)
  let up = hill.rotorWash(at: [0, 0.2, 0])
  #expect(up.y > 0 && up.x < 0)
}

@Test func guardedNeoWithTransceiverIncludesFiveMillimetresOnEveryFace() {
  let profile = SimulatedWorld.profile
  let h = profile.halfExtents
  #expect(h == DroneProfile.neo2HalfExtents)
  let mm = h * 2000.0
  #expect(abs(mm.x - (171 + 10)) < 1e-10)
  #expect(abs(mm.y - (54 + 10)) < 1e-10)
  #expect(abs(mm.z - (167 + 10)) < 1e-10)
  #expect(abs(profile.yawEnvelope(heading: .pi / 2, uncertainty: 0).x - h.z) < 1e-10)
}
