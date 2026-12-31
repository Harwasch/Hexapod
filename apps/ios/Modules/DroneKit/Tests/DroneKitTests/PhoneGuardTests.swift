import Foundation
import Testing
@testable import DroneKit

private final class TestTime: @unchecked Sendable {
  private let lock = NSLock()
  private var value = 0.0
  func now() -> Double { lock.withLock { value } }
  func advance(_ dt: Double) { lock.withLock { value += dt } }
}

private actor PhoneDrone: Drone {
  nonisolated let profile = testProfile
  var lands = 0
  func connect() -> AsyncStream<DroneEvent> { AsyncStream { $0.finish() } }
  func disconnect() {}
  func takeOff() {}
  func land() { lands += 1 }
  func forceLand() {}
  func setSticks(_ sticks: Sticks) {}
  func setGimbal(pitch: Double) {}
  func setRecording(_ on: Bool) {}
}

@Test func actorClockDrivesRenewalAndWatchdogWithoutSleeping() async throws {
  let time = TestTime()
  let drone = PhoneDrone()
  let pilot = FlightGuard(drone: drone, controls: testControls, clock: time.now)
  let draft = testDraft()
  let first = try #require(await pilot.previewMission(draft))
  _ = try #require(await pilot.confirmByPersonPress(first, current: draft, using: testControls))
  time.advance(61)
  for _ in 0..<2 {
    time.advance(0.25)
    await pilot.observe(.init(receivedAt: time.now(), flight: .grounded, motorsOn: false,
      batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero))
    await pilot.update(wish: .init(phase: .hover), pose: .init(time: time.now(), state: .locked,
      body: .init(position: .zero, rotation: [0,0,0,1]), error: 0.01, confidence: 1),
      pictureAt: time.now(), space: Corridor(), returnSeconds: 1)
  }
  #expect(await !pilot.readyForTakeOff)
  let next = try #require(await pilot.previewMission(draft))
  _ = try #require(await pilot.confirmByPersonPress(next, current: draft, using: testControls))
  #expect(await pilot.readyForTakeOff)
  try await pilot.takeOff()
  time.advance(3)
  await pilot.tick()
  #expect(await pilot.decision?.reason == .silent)
  #expect(await drone.lands == 1)
  time.advance(1)
  await pilot.tick()
  #expect(await drone.lands == 2)
}

@Test func helpExplainsTheSpecificLandingObstacle() {
  var f = Fixture()
  f.prime()
  var noSite = f
  noSite.space.shaft = .unknown
  #expect(noSite.step(0, .stop).helpReason == .landingSiteUnverified)
  var route = f
  route.space.shaft = .blocked
  #expect(route.step(0, .land).helpReason == .noSafeDiversion)
  let ordinary = f.step(0, .stop)
  #expect(!ordinary.needsHelp && ordinary.helpReason == nil)
  #expect(f.step(3).helpReason == .landingUnacknowledged)
  f.core.landAccepted(at: 4)
  #expect(f.step(3.1).helpReason == .descentStalled)
  f.telemetry.flight = .landing
  f.telemetry.confirmationRequestedAt = 4.2
  let waiting = f.step(3.2)
  #expect(waiting.needsHelp && waiting.helpReason == .confirmationRequested)
}
