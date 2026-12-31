@testable import DroneSimulated
import DroneKit
import Testing

/// Force the plant into the doorway for a fault injection independent of
/// FlightGuard. It cannot be flown through the guard under these assumptions.
@Test func simulatedDraughtAttacksMidDoor() async throws {
  var world = SimulatedWorld(home: 1)
  let centre = try #require(world.doorway)
  world.launch.position.z = centre.z - 0.03
  for duration in [0.65, 4.0] {
    let drone = SimulatedDrone(world: world)
    _ = await drone.connect()
    try await drone.takeOff()
    _ = await drone.advance(by: 4)
    for _ in 0..<12 {
      await drone.setSticks(.init(right: 0, up: 0, forward: 0.10 / 3, turn: 0))
      _ = await drone.advance()
    }
    let before = await drone.state()
    #expect(!before.contact)
    #expect(abs(before.truth.body.position.z - (centre.z - 0.06)) < 0.03)
    await drone.setDraught(.init(k: 1, near: 2, far: 2, duration: duration))
    var after = before
    for _ in 0..<400 {
      after = await drone.advance(by: 0.01)
      if after.contact { break }
    }
    print("Simulated mid-door 2 m/s", duration, "hit", after.contact,
      "time", after.now - before.now, "m/s", after.truth.velocity.x, "x", after.truth.body.position.x)
    #expect(after.contact == (duration > 1))
    if after.contact { #expect(after.truth.velocity.x > 0.7) }
  }
}
