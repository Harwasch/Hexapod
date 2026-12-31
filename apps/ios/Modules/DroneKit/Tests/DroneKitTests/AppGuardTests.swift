import Foundation
import Testing
@testable import DroneKit

private actor AppDrone: Drone {
  nonisolated let profile: DroneProfile
  private(set) var launches = 0
  init(_ profile: DroneProfile) { self.profile = profile }
  func connect() -> AsyncStream<DroneEvent> { AsyncStream { $0.finish() } }
  func disconnect() {}
  func takeOff() { launches += 1 }
  func land() {}
  func forceLand() {}
  func setSticks(_ sticks: Sticks) {}
  func setGimbal(pitch: Double) {}
  func setRecording(_ on: Bool) {}
}

@Test func theAppsGuardNeverFliesAnUnmeasuredDroneEvenAfterAYes() async throws {
  var real = testProfile
  real.simulated = false
  real.proven = []
  let drone = AppDrone(real)
  let controls = MissionControls.app(ceiling: 10)
  #expect(controls.ceiling == testControls.ceiling)
  let pilot = FlightGuard.app(drone: drone, controls: controls)
  let draft = testDraft()
  if let shown = await pilot.previewMission(draft) {
    _ = await pilot.confirmByPersonPress(shown, current: draft, using: controls)
  }
  await #expect(throws: DroneFailure.self) { try await pilot.takeOff() }
  #expect(await drone.launches == 0)
}
