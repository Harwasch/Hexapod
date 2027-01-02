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

@Test func pressChecksRadioEvenBetweenPictures() async throws {
  let time = TestTime()
  let pilot = FlightGuard(drone: PhoneDrone(), controls: testControls, clock: time.now)
  let draft = testDraft()
  let first = try #require(await pilot.previewMission(draft))
  _ = try #require(await pilot.confirmByPersonPress(first, current: draft, using: testControls))
  time.advance(61)
  await pilot.observe(.init(receivedAt: time.now(), flight: .grounded, motorsOn: false,
    batteryPercent: 90, height: 0, velocity: .zero))
  let shown = try #require(await pilot.previewMission(draft))
  time.advance(0.01)
  await pilot.observe(.init(receivedAt: time.now(), flight: .unknown))
  #expect(await pilot.confirmByPersonPress(shown, current: draft, using: testControls) == nil)
  time.advance(0.01)
  await pilot.observe(.init(receivedAt: time.now(), flight: .grounded, motorsOn: false,
    batteryPercent: 90, height: 0, velocity: .zero))
  #expect(await pilot.confirmByPersonPress(shown, current: draft, using: testControls) == nil)
  let fresh = try #require(await pilot.previewMission(draft))
  time.advance(0.01)
  await pilot.observe(.init(receivedAt: time.now(), flight: .takingOff))
  #expect(await pilot.confirmByPersonPress(fresh, current: draft, using: testControls) == nil)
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

#if os(Linux) && DEBUG
private actor OfflineRadio: Neo2BLE, Neo2UDP {
  func open() throws -> AsyncStream<Data> { throw DroneFailure.notConnected }
  func open(host: String, port: UInt16) throws -> AsyncStream<Data> { throw DroneFailure.notConnected }
  func join(ssid: String, passphrase: String) throws { throw DroneFailure.notConnected }
  func write(_ message: Data) throws { throw DroneFailure.notConnected }
  func send(_ datagram: Data) throws { throw DroneFailure.notConnected }
  func close() {}
}

@Test func restartedFlightHasOneOwnerAndOneGroundPress() async throws {
  let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: file) }
  let journal = RecoveryJournal(file: file)
  let peer = [UInt8(0), 0, 36] + Bytes(repeating: 5, count: 20)
  let other = [UInt8(0), 0, 36] + Bytes(repeating: 6, count: 20)
  func adapter() -> Neo2Drone {
    Neo2Drone(loopbackBLE: OfflineRadio(), loopbackUDP: OfflineRadio(), journal: journal)
  }
  let radio = adapter()
  let pilot = FlightGuard(drone: radio)
  #expect(try await pilot.claimUnresolvedFlight() == nil)
  try journal.mark(peer)
  func abandonBeforeConnect() async throws {
    let prior = FlightGuard(drone: adapter())
    _ = try #require(try await prior.claimUnresolvedFlight())
  }
  try await abandonBeforeConnect()
  #expect(try journal.pending() == peer)
  let claim = try #require(try await pilot.claimUnresolvedFlight())
  let rival = FlightGuard(drone: adapter())
  await #expect(throws: DroneFailure.self) { try await rival.claimUnresolvedFlight() }
  await #expect(throws: DroneFailure.self) { try await rival.confirmGroundByPersonPress(claim) }
  _ = await radio.connect()
  await #expect(throws: DroneFailure.self) { try await radio.disconnect() }
  try journal.mark(other)
  await #expect(throws: DroneFailure.self) { try await pilot.confirmGroundByPersonPress(claim) }
  #expect(try journal.pending() == other)
  try journal.mark(peer)
  try await pilot.confirmGroundByPersonPress(claim)
  #expect(try journal.pending() == nil)
  #expect(await pilot.decision?.landed != true)
  await #expect(throws: DroneFailure.self) { try await pilot.confirmGroundByPersonPress(claim) }
  try journal.mark(peer)
  let later = try #require(try await rival.claimUnresolvedFlight())
  await #expect(throws: DroneFailure.self) { try await rival.confirmGroundByPersonPress(claim) }
  try await rival.confirmGroundByPersonPress(later)
}
#endif

@Test func resumedUpdateCannotEraseSilenceDuringStopHold() async throws {
  let time = TestTime()
  let drone = PhoneDrone()
  let pilot = FlightGuard(drone: drone, controls: testControls, clock: time.now)
  let draft = testDraft()
  let shown = try #require(await pilot.previewMission(draft))
  _ = try #require(await pilot.confirmByPersonPress(shown, current: draft, using: testControls))

  func feed(flying: Bool) async {
    let now = time.now()
    await pilot.observe(.init(receivedAt: now, flight: flying ? .flying : .grounded, motorsOn: flying,
      batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero))
    await pilot.update(wish: .init(phase: .hover), pose: .init(time: now, state: .locked,
      body: .init(position: .zero, rotation: [0,0,0,1]), error: 0.01, confidence: 1),
      pictureAt: now, space: Corridor(shaft: .unknown), returnSeconds: 1)
  }
  await feed(flying: false)
  time.advance(0.25)
  await feed(flying: false)
  try await pilot.takeOff()
  time.advance(0.25)
  await feed(flying: true)
  await pilot.stop()
  #expect(await drone.lands == 0)
  time.advance(3)
  await feed(flying: true)
  await pilot.tick()
  #expect(await drone.lands == 1)
  #expect(await pilot.decision?.helpReason == .landingSiteUnverified)
}
