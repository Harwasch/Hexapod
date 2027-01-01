import DroneKit
import Foundation
import Testing

@testable import DroneSimulated

private func launch(_ air: ResidualDraught? = nil) async throws -> SimulatedDrone {
  var world = SimulatedWorld(home: 1, seed: 1)
  world.residual = air
  let drone = SimulatedDrone(world: world)
  _ = await drone.connect()
  try await drone.takeOff()
  return drone
}

@Test func residualHoverCarriesTheBodyCameraAndVelocity() async throws {
  let still = try await launch()
  let wind = try await launch(ResidualDraught(speed: 0.03, start: 4, degrees: 90))
  let a = await still.advance(by: 4)
  let b = await wind.advance(by: 4)
  #expect(a.flight == .flying && a.truth.body == b.truth.body)
  #expect(a.telemetry == b.telemetry)
  #expect(a.truth.picture().picture.luma == b.truth.picture().picture.luma)
  let calm = await still.advance(by: 5)
  let blown = await wind.advance(by: 5)
  let drift = blown.truth.body.position - calm.truth.body.position
  #expect(abs(drift.x - 0.15) < 1e-10 && abs(drift.z) < 1e-10)
  #expect(abs(blown.truth.velocity.x - calm.truth.velocity.x - 0.03) < 1e-10)
  #expect(blown.truth.camera.position == blown.truth.body.position)
  #expect(blown.truth.picture().picture.luma != calm.truth.picture().picture.luma)
  #expect(!blown.contact)
}

@Test func residualGustStopsAndSwayReturns() async throws {
  let still = try await launch()
  let gust = try await launch(ResidualDraught(speed: 0.25, start: 4.003, degrees: 0, gust: 3))
  let sway = try await launch(ResidualDraught(speed: 0.12, start: 4, degrees: 90, period: 4))
  // Splitting at 6 s adds a tiny final step and three noise draws, so all three runs must split there.
  _ = await still.advance(by: 6)
  _ = await gust.advance(by: 6)
  let part = await sway.advance(by: 6)
  let air = try #require(part.truth.world.residual)
  #expect(abs(air.displacement.x - 0.48 / Double.pi) < 1e-10)
  let calm = await still.advance(by: 2)
  let ended = await gust.advance(by: 2)
  let back = await sway.advance(by: 2)
  let gustDelta = ended.truth.body.position - calm.truth.body.position
  let swayDelta = back.truth.body.position - calm.truth.body.position
  #expect(hypot(gustDelta.x, gustDelta.z + 0.25 * 3) < 1e-10)
  #expect(ended.truth.world.residual?.rate == .zero)
  #expect(abs(ended.truth.velocity.z - calm.truth.velocity.z) < 1e-10)
  #expect(hypot(swayDelta.x, swayDelta.z) < 1e-10)
}

@Test func residualWallDirectionIsChosenOnceAtOnset() throws {
  let world = SimulatedWorld(home: 1)
  var air = try ResidualDraught(speed: 0.45, start: 1)
  air.advance(from: 0, to: 0.9, at: [-1.9, 1, 0], boxes: world.boxes)
  #expect(air.rate == .zero)
  air.advance(from: 1, to: 2, at: [1.9, 1, 0], boxes: world.boxes)
  air.advance(from: 2, to: 3, at: [-1.9, 1, 0], boxes: world.boxes)
  #expect(air.displacement == [0.9, 0, 0])
  #expect(throws: DroneFailure.self) { try ResidualDraught(speed: 0.451, start: 0) }
  #expect(throws: DroneFailure.self) { try ResidualDraught(speed: .nan, start: 0) }
  #expect(throws: DroneFailure.self) { try ResidualDraught(speed: 0.03, start: 0, period: 0) }
}

@Test func residualCanCauseARealSweptContactAndStopsOnTheGround() async throws {
  let drone = try await launch(ResidualDraught(speed: 0.45, start: 3, degrees: 90))
  let hit = await drone.advance(by: 10)
  #expect(hit.contact)
  try await drone.land()
  let down = await drone.advance(by: 6)
  let later = await drone.advance(by: 1)
  #expect(down.flight == .grounded && down.truth.world.residual?.rate == .zero)
  #expect(down.truth.body == later.truth.body)
}
