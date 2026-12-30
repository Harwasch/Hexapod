import DroneKit
import Foundation
import Testing

@testable import DroneSupport

// The real FlightGuard on the real clock, with an aircraft that does as each test says.

private struct Room: FreeSpace {
  var below: LandingShaft
  var ceiling: Double? { 10 }
  func freeTravel(from: World, along: World, halfExtents: World, limit: Double) -> Double { limit }
  func landingShaft(at: World, halfExtents: World) -> LandingShaft { below }
}

private actor Aircraft: Drone, DroneTracking, DroneExploring, DroneDecoder {
  nonisolated let profile = testProfile
  private(set) var connects = 0, launches = 0, lands = 0, forced = 0
  private(set) var moved = false
  private var output: AsyncStream<DroneEvent>.Continuation?
  private var flight = Telemetry.Flight.grounded
  private var budget = ReturnBudget.seconds(0)
  private var clear = true
  private var holdLaunch = false
  private var held: CheckedContinuation<Void, Never>?

  func fly() { flight = .flying }
  func ground() { flight = .grounded }
  func cover() { clear = false }
  func route(_ value: ReturnBudget) { budget = value }
  func hold() { holdLaunch = true }
  func forgetMotion() { moved = false }
  func release() {
    held?.resume()
    held = nil
  }

  func connect() -> AsyncStream<DroneEvent> {
    connects += 1
    let pair = AsyncStream<DroneEvent>.makeStream()
    output = pair.continuation
    output?.yield(.link(.ready))
    return pair.stream
  }
  func drop() {
    output?.yield(.link(.lost("radio")))
    output?.finish()
    output = nil
  }
  func disconnect() {}
  func emit(_ only: Telemetry.Flight? = nil) {
    let now = ProcessInfo.processInfo.systemUptime
    let state = only ?? flight
    let up = state != .grounded
    output?.yield(
      .telemetry(
        Telemetry(
          receivedAt: now, flight: state, motorsOn: up, batteryPercent: 90, height: up ? 1 : 0,
          velocity: .zero, attitude: .zero)))
    output?.yield(
      .video(VideoUnit(codec: .hevc, receivedAt: now, keyframe: true, annexB: Data([1]))))
  }

  func takeOff() async {
    launches += 1
    if holdLaunch { await withCheckedContinuation { held = $0 } }
  }
  func land() { lands += 1 }
  func forceLand() { forced += 1 }
  func setSticks(_ sticks: Sticks) { if sticks != .neutral { moved = true } }
  func setGimbal(pitch: Double) {}
  func setRecording(_ on: Bool) {}

  func decode(_ unit: VideoUnit, lens: Lens) -> CameraFrame? {
    CameraFrame(time: unit.receivedAt, width: 1, height: 1, luma: [10], lens: lens)
  }
  func begin(scan: SpinScan, profile: DroneProfile) {}
  func track(_ frame: CameraFrame, telemetry: Telemetry?) -> PoseEstimate {
    var pose = testPose
    pose.position.y += telemetry?.height ?? 0
    return PoseEstimate(
      time: frame.time, state: .locked, body: pose, camera: pose, error: 0.02, confidence: 0.9)
  }
  func takeDepth() -> DepthView? { nil }
  func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) {}
  func observe(_ depth: DepthView) {}
  func wish(pose: PoseEstimate, telemetry: Telemetry, now: Double) -> FlightWish {
    FlightWish(phase: .explore, velocity: World(0.2, 0, 0))
  }
  func returnBudget() -> ReturnBudget { budget }
  func freeSpace() -> any FreeSpace {
    Room(
      below: clear
        ? .clear(surfaceHeight: 0, seenAt: ProcessInfo.processInfo.systemUptime) : .blocked)
  }
  func progress() -> ScanProgress { ScanProgress(coverage: 0.4) }
  func saved() -> Data { Data([7]) }
}

/// The newest thing the screens were told.
private actor Screen {
  private(set) var stage = DroneStage.spin
  private(set) var seen = Set<DroneStage>()
  private(set) var last: MissionDisplay?
  init(_ mission: DroneMission) {
    let displays = mission.displays
    Task { for await value in displays { await self.show(value.display) } }
  }
  private func show(_ value: MissionDisplay) {
    last = value
    stage = value.flow.stage
    seen.insert(stage)
  }
}

private func pump(
  _ aircraft: Aircraft, seconds: Double = 8, line: Int = #line, until check: () async -> Bool
) async throws {
  let end = ProcessInfo.processInfo.systemUptime + seconds
  while ProcessInfo.processInfo.systemUptime < end {
    await aircraft.emit()
    if await check() { return }
    try await Task.sleep(for: .milliseconds(30))
  }
  Issue.record("Timed out in the wait at line \(line)")
}

private func pump(_ aircraft: Aircraft, for seconds: Double) async throws {
  let end = ProcessInfo.processInfo.systemUptime + seconds
  while ProcessInfo.processInfo.systemUptime < end {
    await aircraft.emit()
    try await Task.sleep(for: .milliseconds(30))
  }
}

private func ready(_ aircraft: Aircraft, _ journal: FlightJournal) async throws
  -> (mission: DroneMission, screen: Screen)
{
  var flow = DroneFlow()
  flow.start()
  flow.mapped()
  let mission = DroneMission(
    aircraft: aircraft, tracking: aircraft, explorer: aircraft, decoder: aircraft, flow: flow,
    journal: journal)
  let screen = Screen(mission)
  await mission.connect()
  try await pump(aircraft) { await screen.stage == .place }
  let room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
  try await mission.place(scan: room.scan(launch: testPose), space: room.space)
  try await pump(aircraft) { await screen.last?.canLaunch == true }
  try await pump(aircraft, for: 0.5)
  return (mission, screen)
}

private func flying(_ aircraft: Aircraft, _ journal: FlightJournal) async throws
  -> (mission: DroneMission, screen: Screen)
{
  let (mission, screen) = try await ready(aircraft, journal)
  #expect(await mission.slide(1) == true)
  #expect(await aircraft.launches == 1)
  await aircraft.fly()
  try await pump(aircraft) { await screen.stage == .explore }
  try await pump(aircraft) { await aircraft.moved }
  return (mission, screen)
}

@Test func linkDropRejoinsForLandingOnly() async throws {
  let aircraft = Aircraft()
  let journal = temporaryJournal()
  let (mission, screen) = try await flying(aircraft, journal)
  await aircraft.drop()
  try await pump(aircraft) { await screen.seen.contains(.reconnecting) }
  try await pump(aircraft) { await aircraft.connects == 2 }
  await aircraft.forgetMotion()
  let before = await aircraft.lands
  try await pump(aircraft) { await aircraft.lands > before }
  #expect(await screen.stage.needsStop)
  #expect(await mission.slide(1) == false)
  await #expect(throws: (any Error).self) { try await mission.close() }
  #expect(journal.pending() != nil)
  await aircraft.ground()
  try await pump(aircraft) { await screen.stage == .swap }
  #expect(await aircraft.launches == 1)
  #expect(await aircraft.moved == false)
  #expect(journal.pending() == nil)
  try await mission.close()
}

@Test func relaunchWithUnresolvedFlight() async throws {
  let journal = temporaryJournal()
  var first: DroneMission? = try await flying(Aircraft(), journal).mission
  #expect(first != nil)
  first = nil
  let left = try #require(journal.pending())
  let aircraft = Aircraft()
  await aircraft.fly()
  let mission = DroneMission(
    aircraft: aircraft, tracking: aircraft, explorer: aircraft, decoder: aircraft,
    flow: .unresolved(leg: left.leg), journal: journal)
  let screen = Screen(mission)
  await mission.connect()
  try await pump(aircraft) { await aircraft.lands > 0 }
  #expect(await screen.seen.contains(.unresolved))
  #expect(await screen.stage.needsStop)
  #expect(await mission.slide(1) == false)
  await aircraft.ground()
  try await pump(aircraft) { await screen.stage == .swap }
  #expect(await screen.last?.flow.recovered == true)
  #expect(await aircraft.launches == 0)
  #expect(await aircraft.moved == false)
  #expect(journal.pending() == nil)
  try await mission.close()
}

@Test func oneFalseGroundReportIsNotLanded() async throws {
  let aircraft = Aircraft()
  let journal = temporaryJournal()
  let (mission, screen) = try await flying(aircraft, journal)
  await aircraft.emit(.grounded)
  try await pump(aircraft, for: 1)
  #expect(await screen.seen.contains(.swap) == false)
  #expect(journal.pending() != nil)
  mission.stop()
  await aircraft.ground()
  try await pump(aircraft) { await screen.stage == .swap }
  try await mission.close()
}

@Test func stopLandsWhileLaunchIsStuck() async throws {
  let aircraft = Aircraft()
  let (mission, screen) = try await ready(aircraft, temporaryJournal())
  await aircraft.hold()
  let slide = Task { await mission.slide(1) }
  try await pump(aircraft) { await aircraft.launches == 1 }
  mission.stop()
  try await pump(aircraft) { await aircraft.lands > 0 }
  await aircraft.release()
  _ = await slide.value
  await aircraft.fly()
  try await pump(aircraft, for: 0.5)
  #expect(await aircraft.moved == false)
  #expect(await screen.stage.needsStop)
  await aircraft.ground()
  try await pump(aircraft) { await screen.stage == .swap }
  try await mission.close()
}

@Test func returnBudgetReachesTheGuard() async throws {
  let aircraft = Aircraft()
  let (mission, screen) = try await flying(aircraft, temporaryJournal())
  #expect(await aircraft.lands == 0)
  // 90% of 900 s is left. The way home and the reserve together need more.
  await aircraft.route(.seconds(700))
  try await pump(aircraft) { await aircraft.lands > 0 }
  await aircraft.ground()
  try await pump(aircraft) { await screen.stage == .swap }
  try await mission.close()

  let lost = Aircraft()
  await lost.route(.noKnownWayHome)
  let (second, view) = try await ready(lost, temporaryJournal())
  #expect(await second.slide(1) == false)
  #expect(await lost.launches == 0)
  try await pump(lost) { await view.stage == .ready }
}

@Test func onlyAPersonLandsOnUnclearGround() async throws {
  let aircraft = Aircraft()
  let (mission, screen) = try await flying(aircraft, temporaryJournal())
  #expect(await mission.landHere() == false)
  await aircraft.cover()
  mission.stop()
  try await pump(aircraft) { await screen.stage == .obstructed }
  try await pump(aircraft, for: 0.5)
  #expect(await aircraft.lands == 0)
  #expect(await mission.landHere() == true)
  try await pump(aircraft) { await aircraft.lands > 0 }
  await aircraft.ground()
  try await pump(aircraft) { await screen.stage == .swap }
  try await mission.close()
}
