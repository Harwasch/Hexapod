import DroneKit
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

struct OpenSpace: FreeSpace {
  func freeTravel(from: World, along: World, halfExtents: World, limit: Double) -> Double { limit }
}

private actor Rig: Drone, DroneTracking, FlightExplorer, DroneDecoder, MissionGuard, DronePreview {
  nonisolated let profile: DroneProfile
  var word = GuardStatus()
  func say(_ value: GuardStatus) { word = value }
  func status() -> GuardStatus { word }
  func landHere() {}
  private(set) var home: ReturnBudget?
  private(set) var phase: FlightWish.Phase?
  func returnBudget() -> ReturnBudget { .seconds(12) }
  private(set) var stops = 0, lands = 0, steers = 0, launches = 0, previews = 0
  private(set) var recording = false
  private var ack: CheckedContinuation<Void, Never>?
  private var blocked: CheckedContinuation<Void, Never>?
  private(set) var blockedFrame = false
  init(real: Bool = false) {
    var p = testProfile
    p.simulated = !real
    profile = p
  }
  func connect() async -> AsyncStream<DroneEvent> { AsyncStream { $0.finish() } }
  func disconnect() {}
  func takeOff() { Issue.record("Bypassed guard") }
  func forceLand() { Issue.record("Bypassed guard") }
  func setSticks(_ sticks: Sticks) { Issue.record("Bypassed guard") }
  func setGimbal(pitch: Double) {}
  func setRecording(_ on: Bool) { recording = on }
  func observe(_ sample: Telemetry) {}
  private struct Permission {
    var core: FlightGuardCore
    var shown: ShownMission?
  }
  private let permission = Mutex<Permission?>(nil)
  nonisolated func holding(_ controls: MissionControls?) -> Rig {
    let core = FlightGuardCore(profile: profile, controls: controls)
    permission.withLock { $0 = Permission(core: core) }
    return self
  }
  nonisolated var shown: ShownMission? { permission.withLock { $0?.shown } }
  func previewMission(_ draft: Mission) -> ShownMission? {
    permission.withLock {
      let shown = $0?.core.previewMission(draft, at: 1)
      $0?.shown = shown
      return shown
    }
  }
  func confirmByPersonPress(
    _ shown: ShownMission, current: Mission, using controls: MissionControls
  ) -> Mission? {
    permission.withLock {
      $0?.core.confirmByPersonPress(shown, current: current, using: controls, at: 1)
    }
  }
  func withdrawArea(_ id: String) {}
  func decided(_ outcome: WebAnswer) {}
  func claimUnresolvedFlight() -> UnresolvedFlight? { nil }
  func confirmGroundByPersonPress(_ receipt: UnresolvedFlight) {}
  func configure(mission: Mission, aircraftCeiling: Double, legalCeiling: Double) {}
  func stop() { stops += 1 }
  func land() { lands += 1 }
  func steer(_ order: FlightOrder, pose: PoseEstimate, at: Double, mark: UInt64) {
    home = order.home
    phase = order.wish.phase
    steers += 1
  }
  private var answer: FlightGuardCore.Reason?
  func decide(_ reason: FlightGuardCore.Reason) { answer = reason }
  func verdict() -> FlightGuardCore.Reason? { answer }
  private(set) var heard = 0
  func order(pose: PoseEstimate, telemetry: Telemetry, now: Double?) -> FlightOrder {
    FlightOrder(FlightWish(phase: now == nil ? .hover : .turn), space: freeSpace(), home: returnBudget())
  }
  func observeGuard(_ reason: FlightGuardCore.Reason, at time: Double, windAllowance: Double) {
    heard += 1
  }
  private(set) var calledHome = 0
  func comeHome() { calledHome += 1 }
  func launch() async {
    launches += 1
    if released { return }
    await withCheckedContinuation { ack = $0 }
  }
  /// For good, also when it comes before the wait it ends.
  private var released = false
  func release() {
    released = true
    ack?.resume()
    ack = nil
    blocked?.resume()
    blocked = nil
  }
  func begin(scan: SpinScan, profile: DroneProfile) {}
  func track(_ frame: CameraFrame, telemetry: Telemetry?) async -> PoseEstimate {
    if frame.time > 1, !released {
      blockedFrame = true
      await withCheckedContinuation { blocked = $0 }
    }
    return estimate(frame.time)
  }
  func takeDepth() -> DepthView? { nil }
  func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) {}
  func observe(_ depth: DepthView) {}
  func wish(pose: PoseEstimate, telemetry: Telemetry, now: Double) -> FlightWish {
    FlightWish(phase: .turn)
  }
  func freeSpace() -> any FreeSpace { OpenSpace() }
  func progress() -> ScanProgress { 
    ScanProgress(coverage: 0.4, secondsLeft: 100, path: [World(1, 1, 0), World(2, 1, 0)])
  }
  func saved() -> Data { Data([7]) }
  func decode(_ unit: VideoUnit, lens: Lens) -> DecodedPicture? {
    DecodedPicture(
      CameraFrame(time: unit.receivedAt, width: 1, height: 1, luma: [10], lens: lens))
  }
  func send(
    frame: CameraFrame, depth: DepthView?, pose: PoseEstimate, telemetry: Telemetry, leg: Int,
    path: [FlightSample], ahead: WayAhead?, board: FlightBoard?
  ) -> WebAnswer? {
    previews += 1
    return nil
  }
}

private func unit(_ time: Double) -> DroneEvent {
  .video(VideoUnit(codec: .hevc, receivedAt: time, keyframe: true, annexB: Data([1])))
}

struct TimedOut: Error {}

/// Ends the test when it gives up: whatever comes next could wait for something that never happens.
/// Generous, because a busy test machine can leave a task waiting for seconds.
func eventually(
  isolation: isolated (any Actor)? = #isolation, _ check: () async -> Bool
) async throws {
  let end = ContinuousClock.now + .seconds(20)
  while ContinuousClock.now < end {
    if await check() { return }
    try await Task.sleep(for: .milliseconds(5))
  }
  throw TimedOut()
}

func temporaryJournal() -> FlightJournal {
  FlightJournal(
    file: FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString))
}

private final class FakeClock: Sendable { let now = Mutex(1.0) }

private func rigMission(
  _ rig: Rig, flow: DroneFlow? = nil, time: FakeClock = FakeClock(), journal: FlightJournal? = nil
) async throws -> DroneMission {
  var initial = flow ?? DroneFlow()
  initial.start()
  initial.mapped()
  initial.pair()
  let mission = DroneMission(
    aircraft: rig, tracking: rig, explorer: rig, decoder: rig, preview: rig,
    flow: initial, journal: journal ?? temporaryJournal(), ceiling: 3, clock: { time.now.withLock { $0 } },
    guardFactory: { _, controls in rig.holding(controls) })
  await mission.receive(.link(.ready))
  let room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
  try await mission.place(scan: room.scan(launch: testPose), space: room.space, plan: FlightPlan(.room(room)))
  await mission.receive(.telemetry(sample(1)))
  await mission.receive(unit(1))
  try await eventually { await rig.steers == 1 }
  return mission
}

@Test func immediateStopDuringStalls() async throws {
  let rig = Rig()
  let time = FakeClock()
  let mission = try await rigMission(rig, time: time)
  let ack = Task { await mission.slide(1, shown: rig.shown) }
  try await eventually { await rig.launches == 1 }
  let steers = await rig.steers
  time.now.withLock { $0 = 1.4 }
  await mission.receive(.telemetry(sample(1.1, .flying)))
  await mission.receive(unit(1.2))
  try await eventually { await rig.blockedFrame }
  mission.stop()
  try await eventually { await rig.stops == 1 }
  mission.stop(background: true)
  try await eventually { await rig.lands == 1 }
  await mission.receive(.telemetry(sample(1.3, .landing)))
  await rig.say(GuardStatus(landed: true))
  await mission.receive(.telemetry(sample(1.4)))
  await rig.release()
  _ = await ack.value
  var iterator = mission.displays.makeAsyncIterator()
  let landed = await iterator.next()?.display
  #expect(landed?.flow.stage == .swap)
  #expect(landed?.checkpoint == Data([7]))
  #expect(await rig.steers == steers)
  #expect(await rig.home == .seconds(12))
  try await mission.close()
}

@Test func pauseHoversAndStillGetsHome() async throws {
  let rig = Rig()
  let time = FakeClock()
  let mission = try await rigMission(rig, time: time)
  await rig.release()
  #expect(await mission.slide(1, shown: rig.shown))
  var clock = 1.0
  func look(battery: Double = 80) async throws {
    let steers = await rig.steers
    clock += 0.2
    time.now.withLock { $0 = clock + 0.05 }
    var t = sample(clock, .flying)
    t.batteryPercent = battery
    await mission.receive(.telemetry(t))
    await mission.receive(unit(clock + 0.01))
    try await eventually { await rig.steers > steers }
  }
  func stage() async -> DroneStage? {
    var iterator = mission.displays.makeAsyncIterator()
    return await iterator.next()?.display.flow.stage
  }
  try await look()
  #expect(await rig.phase == .turn)
  await mission.pause()
  #expect(await stage() == .paused)
  try await look()
  #expect(await rig.phase == .hover)
  #expect(await rig.home == .seconds(12))
  await mission.carryOn()
  try await look()
  #expect(await rig.phase == .turn)
  #expect(await rig.calledHome == 0)
  // The pause may not eat up the way home.
  await mission.pause()
  try await look(battery: 21)
  try await eventually { await rig.calledHome == 1 }
  try await look(battery: 21)
  // Stop is stronger than both.
  await mission.pause()
  mission.stop()
  try await eventually { await rig.stops == 1 }
  #expect(await mission.comeHome() == false)
  await mission.carryOn()
  #expect(await stage() == .stop)
  #expect(await rig.calledHome == 1)
}

@Test func showsOnlyTheWayTheGuardAccepted() async throws {
  let rig = Rig()
  let time = FakeClock()
  let mission = try await rigMission(rig, time: time)
  await rig.release()
  #expect(await mission.slide(1, shown: rig.shown))
  var clock = 1.0
  func look(_ reason: FlightGuardCore.Reason) async throws -> WayAhead? {
    await rig.decide(reason)
    let heard = await rig.heard
    clock += 0.6
    time.now.withLock { $0 = clock + 0.05 }
    await mission.receive(.telemetry(sample(clock, .flying)))
    await mission.receive(unit(clock + 0.01))
    try await eventually { await rig.heard > heard }
    return await way()
  }
  func way() async -> WayAhead? {
    // Waits behind the picture that is being handled.
    await mission.carryOn()
    var iterator = mission.displays.makeAsyncIterator()
    return await iterator.next()?.display.ahead
  }
  #expect(try await look(.stale) == nil)
  let ahead = try await look(.explorer)
  #expect(ahead?.points == [World(1, 1, 0), World(2, 1, 0)])
  // The battery's hundred seconds, without the twelve for the way home.
  #expect(ahead?.secondsLeft == 88)
  #expect(try await look(.stale) == nil)
  #expect(try await look(.explorer) != nil)
  await mission.pause()
  var iterator = mission.displays.makeAsyncIterator()
  #expect(await iterator.next()?.display.ahead == nil)
}

@Test func unprovenRealModelCannotLaunch() async throws {
  let rig = Rig(real: true)
  let mission = try await rigMission(rig)
  await mission.receive(unit(.nan))
  await mission.receive(unit(0.95))
  #expect(await mission.slide(1, shown: rig.shown) == false)
  #expect(await rig.launches == 0)
  #expect(await rig.steers == 1)
}

@MainActor private final class FakeBackground: BackgroundTime {
  var expire: (@MainActor @Sendable () -> Void)?
  var ended = [Int]()
  func begin(_ expired: @escaping @MainActor @Sendable () -> Void) -> Int? {
    expire = expired
    return 7
  }
  func end(_ id: Int) { ended.append(id) }
}

@Test(arguments: [false, true]) @MainActor func backgroundEntryInFlight(expires: Bool) async throws
{
  let rig = Rig()
  let time = FakeClock()
  let journal = temporaryJournal()
  let mission = try await rigMission(rig, time: time, journal: journal)
  let ack = Task { await mission.slide(1, shown: rig.shown) }
  try await eventually { await rig.launches == 1 }
  #expect(journal.pending() == FlightJournal.Record(model: "fixture", leg: 0))
  await rig.release()
  _ = await ack.value
  let steers = await rig.steers
  time.now.withLock { $0 = 1.2 }
  await mission.receive(.telemetry(sample(1.1, .flying)))
  let background = FakeBackground()
  let hold = LandingHold(background)
  hold.keep(until: mission)
  mission.stop(background: true)
  try await eventually { await rig.lands == 1 }
  await mission.receive(unit(1.15))
  #expect(await rig.steers == steers)
  #expect(background.ended.isEmpty)
  if expires {
    background.expire?()
    #expect(background.ended == [7])
    #expect(journal.pending() != nil)
  }
  await rig.say(GuardStatus(landed: true))
  await mission.receive(.telemetry(sample(1.2)))
  try await eventually { background.ended == [7] }
  #expect(journal.pending() == nil)
}

@Test func noRecordNoFlight() async throws {
  let blocked = FlightJournal(file: URL(fileURLWithPath: "/dev/null/flight"))
  let rig = Rig()
  let mission = try await rigMission(rig, journal: blocked)
  #expect(await mission.slide(1, shown: rig.shown) == false)
  #expect(await rig.launches == 0)
}
