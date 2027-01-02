import DroneKit
import Foundation
import Synchronization
import Testing

@testable import DroneSupport

// The guard's own rules (FlightGuardCore) on a clock that moves only when a test says so, with an
// aircraft that does as it is told. FlightGuard itself reads the system clock: on a busy test machine
// it rightly lands a mission that falls silent.

final class TestClock: Sendable {
  /// The calls of the flight loop, in the order they came.
  let calls = Mutex([String]())
  func call(_ name: String) { calls.withLock { $0.append(name) } }
  private let value = Mutex(100.0)
  var now: Double { value.withLock { $0 } }
  func advance() { value.withLock { $0 += 0.04 } }
}

actor CoreGuard: MissionGuard {
  private let drone: Aircraft
  private let clock: TestClock
  private var core: FlightGuardCore
  private var telemetry = Telemetry(receivedAt: -.infinity, flight: .unknown)
  private var wish = FlightWish(phase: .hover)
  private var pose = PoseEstimate(time: -.infinity, state: .lost)
  private var pictureAt = -Double.infinity, appAt = -Double.infinity
  private var space: any FreeSpace = Room(below: .unknown)
  private var home = ReturnBudget.noKnownWayHome
  /// Every picture as the guard got it.
  private(set) var marks = [(time: Double, mark: UInt64)]()
  private var running = false
  private var decision: FlightGuardCore.Decision?
  private(set) var observed = 0, steers = 0
  init(_ drone: Aircraft, _ clock: TestClock, _ controls: MissionControls?) {
    (self.drone, self.clock) = (drone, clock)
    core = FlightGuardCore(profile: drone.profile, controls: controls)
  }
  func previewMission(_ draft: Mission) -> ShownMission? {
    core.previewMission(draft, at: clock.now)
  }
  func confirmByPersonPress(
    _ shown: ShownMission, current: Mission, using controls: MissionControls
  ) async -> Mission? {
    let mission = core.confirmByPersonPress(
      shown, current: current, using: controls, at: clock.now)
    if mission != nil { confirms += 1 }
    if holdYes { await withCheckedContinuation { held = $0 } }
    return mission
  }
  var mission: Mission? { core.mission }
  /// Presses the guard accepted, and what was taken back.
  private(set) var confirms = 0
  private(set) var withdrawn = [String]()
  func withdrawArea(_ id: String) {
    core.withdrawArea(id)
    withdrawn.append(id)
  }
  func claimUnresolvedFlight() -> UnresolvedFlight? { nil }
  func confirmGroundByPersonPress(_ receipt: UnresolvedFlight) {}
  private var holdYes = false
  private var held: CheckedContinuation<Void, Never>?
  var waiting: Bool { held != nil }
  func hold() { holdYes = true }
  func release() {
    holdYes = false
    held?.resume()
    held = nil
  }

  func observe(_ sample: Telemetry) async {
    observed += 1
    if sample.receivedAt > telemetry.receivedAt { telemetry = sample }
    if !running && sample.motorsOn == true { await run(.none) }
  }
  /// The way home that came with the last picture, and when that picture was taken.
  var route: (quote: HomeQuote?, picture: Double) { (quote, pictureAt) }
  private var quote: HomeQuote?
  private var decided = 0
  func verdict() async -> FlightGuardCore.Reason? {
    let mine = steers
    for _ in 0..<500 where running && decided < mine {
      try? await Task.sleep(for: .milliseconds(1))
    }
    return running && decided >= mine ? decision?.reason : nil
  }
  func steer(_ order: FlightOrder, pose: PoseEstimate, at: Double, mark: UInt64) {
    clock.call("steer")
    marks.append((at, mark))
    quote = order.route
    phases.insert(order.wish.phase)
    (self.wish, self.pose, self.space, self.home) = (order.wish, pose, order.space, order.home)
    (pictureAt, appAt) = (at, clock.now)
    if !running && telemetry.flight == .grounded && decision?.landed != true { _ = decide(.none) }
    steers += 1
  }
  func launch() async throws {
    let result = decide(.takeOff)
    guard result.action == .takeOff else {
      throw DroneFailure.refused(String(describing: result.reason))
    }
    running = true
    await drone.takeOff()
  }
  func stop() async { await run(.stop) }
  func land() async { await run(.land) }
  /// A person's words about the ground, and the wishes the guard was given.
  private(set) var heres = 0
  private(set) var phases = Set<FlightWish.Phase>()
  func landHere() async {
    heres += 1
    await run(.landHere)
  }
  func tick() async { if running { await run(.none) } }
  func setRecording(_ on: Bool) {}
  private var notice: FlightNotice?
  private var lost: FlightHelp?
  /// As a guard that has no way home says it, before that guard is joined.
  func lose(_ value: FlightHelp?) { lost = value }
  func warn(_ value: FlightNotice?) { notice = value }
  func status() -> GuardStatus {
    guard let decision else { return GuardStatus() }
    return GuardStatus(
      notice: notice ?? FlightNotice(decision), landing: decision.landing,
      descends: GuardStatus.descends(decision),
      help: lost ?? decision.helpReason.map(FlightHelp.init), landed: decision.landed,
      placed: decision.reason == .explorer)
  }
  private func decide(_ command: FlightGuardCore.OperatorCommand) -> FlightGuardCore.Decision {
    let value = core.step(
      now: clock.now, wish: wish, pose: pose, telemetry: telemetry, pictureAt: pictureAt,
      space: space, appAt: appAt, command: command, returnBudget: home)
    decision = value
    decided = steers
    clock.call("decide")
    return value
  }
  private func run(_ command: FlightGuardCore.OperatorCommand) async {
    let result = decide(command)
    running = !result.landed
    if result.action == .land {
      await drone.land()
      core.landAccepted(at: clock.now)
    }
    await drone.setSticks(result.sticks)
  }
}

private struct Room: FreeSpace {
  var below: LandingShaft
  var open = true
  var ceiling: Double? { 10 }
  func freeTravel(from: World, along: World, halfExtents: World, limit: Double) -> Double {
    open ? limit : 0
  }
  func landingShaft(at: World, halfExtents: World) -> LandingShaft { below }
}

actor Aircraft: Drone, DroneTracking, FlightExplorer, DroneDecoder, OpeningRefusals {
  private(set) var refusedOpenings = Set<String>()
  func giveUp(_ area: String) { refusedOpenings.insert(area) }
  nonisolated let profile = testProfile
  nonisolated let clock: TestClock
  init(_ clock: TestClock) { self.clock = clock }
  private var mute = false
  var linked: Bool { output != nil && !mute }
  private(set) var connects = 0, launches = 0, lands = 0, forced = 0
  private(set) var moved = false
  private var output: AsyncStream<DroneEvent>.Continuation?
  private var flight = Telemetry.Flight.grounded
  private var height = 0.0
  private var budget = ReturnBudget.seconds(0)
  private var clear = true
  private var holdLaunch = false
  private var held: CheckedContinuation<Void, Never>?

  func fly() { flight = .flying }
  func ground() { flight = .grounded }
  func cover() { clear = false }
  private var finished = false
  /// The explorer has nothing left to do but to come down.
  func finish() { finished = true }
  private var charge = 90.0
  func drain(to percent: Double) { charge = percent }
  private var frozen = false
  private var light = UInt8(10)
  /// The camera repeats its last picture, each time as a new one.
  func freeze() { frozen = true }
  private var blind = false
  private var broad = false
  /// The tracker knows where the drone is, but only roughly.
  func blur(_ on: Bool) { broad = on }
  /// The tracker no longer knows where the drone is.
  func blindfold(_ on: Bool) { blind = on }
  func route(_ value: ReturnBudget) { budget = value }
  func hold() { holdLaunch = true }
  func forgetMotion() { moved = false }
  func release() {
    holdLaunch = false
    held?.resume()
    held = nil
  }

  func connect() -> AsyncStream<DroneEvent> {
    connects += 1
    let pair = AsyncStream<DroneEvent>.makeStream()
    output = pair.continuation
    if !mute { output?.yield(.link(.ready)) }
    return pair.stream
  }
  func silence() { mute = true }
  func answer() {
    mute = false
    output?.yield(.link(.ready))
  }
  func drop() {
    output?.yield(.link(.lost("radio")))
    output?.finish()
    output = nil
  }
  func disconnect() {}
  func emit(_ only: Telemetry.Flight? = nil) {
    guard linked else { return }
    let now = clock.now
    var state = only ?? flight
    let up = state != .grounded
    // It climbs as a drone does. A jump of a metre is a lost position to the guard.
    let rises = up && height < 1
    height = up ? min(1, height + 0.04) : 0
    if rises && state == .flying { state = .takingOff }
    output?.yield(
      .telemetry(
        Telemetry(
          receivedAt: now, flight: state, motorsOn: up, batteryPercent: charge, height: height,
          velocity: World(0, rises ? 1 : 0, 0), attitude: .zero)))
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

  func decode(_ unit: VideoUnit, lens: Lens) -> DecodedPicture? {
    if !frozen { light &+= 1 }
    return DecodedPicture(
      CameraFrame(time: unit.receivedAt, width: 1, height: 1, luma: [light], lens: lens))
  }
  func begin(scan: SpinScan, profile: DroneProfile) {}
  func track(_ frame: CameraFrame, telemetry: Telemetry?) -> PoseEstimate {
    clock.call("track")
    if blind {
      camera = nil
      return PoseEstimate(time: frame.time, state: .lost)
    }
    var pose = testPose
    pose.position.y += telemetry?.height ?? 0
    camera = (frame.time, pose)
    return PoseEstimate(
      time: frame.time, state: .locked, body: pose, camera: pose, error: broad ? 0.11 : 0.02,
      confidence: 0.9)
  }
  private var camera: (time: Double, pose: Pose)?
  private var measures = true
  func unmeasure() { measures = false }
  func takeDepth() -> DepthView? {
    guard measures else { return nil }
    return camera.map {
      DepthView(
        time: $0.time, width: 8, height: 8, metres: Array(repeating: 2, count: 64), lens: testLens,
        camera: $0.pose, relativeError: 0.05)
    }
  }
  func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) {
    self.resume = resume
  }
  private(set) var resume: Data?
  private(set) var area: Mission?
  func configure(mission: Mission, aircraftCeiling: Double, legalCeiling: Double) { area = mission }
  private(set) var depth: DepthView?
  func observe(_ depth: DepthView) {
    clock.call("observe")
    self.depth = depth
  }
  /// Like the explorer: wants to go another way once the guard refuses, and hears of a refusal only for
  /// the wish it was last asked for.
  private(set) var wishes = [World]()
  private(set) var heard = [FlightGuardCore.Reason]()
  private var askedAt = -Double.infinity
  private var refused = false
  private var walled = false
  func wall() { walled = true }
  private var pondering: Duration?
  /// The next wish takes this long, as planning a whole room does.
  func ponder(_ time: Duration) { pondering = time }
  func order(pose: PoseEstimate, telemetry: Telemetry, now: Double?) async -> FlightOrder {
    clock.call("order")
    if now != nil, let time = pondering {
      pondering = nil
      try? await Task.sleep(for: time)
    }
    let space = freeSpace()
    guard let now else {
      return FlightOrder(FlightWish(phase: .hover), space: space, home: budget)
    }
    askedAt = now
    let wish = self.wish(pose: pose, telemetry: telemetry, now: now)
    wishes.append(wish.velocity)
    return FlightOrder(
      wish, space: space, home: budget,
      route: HomeQuote(
        time: pose.time, points: [World(0, 1, 0)], travelSeconds: 1, landingSeconds: 2))
  }
  func comeHome() {}
  func observeGuard(_ reason: FlightGuardCore.Reason, at time: Double, windAllowance: Double) {
    clock.call("heard")
    guard time == askedAt else { return }
    heard.append(reason)
    refused = reason != .explorer
  }
  func wish(pose: PoseEstimate, telemetry: Telemetry, now: Double) -> FlightWish {
    if finished { return FlightWish(phase: .land, gimbalPitch: -1) }
    return FlightWish(phase: .explore, velocity: refused ? World(0, 0, 0.2) : World(0.2, 0, 0))
  }
  func returnBudget() -> ReturnBudget { budget }
  func freeSpace() -> any FreeSpace {
    Room(
      below: clear
        ? .clear(surfaceHeight: 0, seenAt: clock.now) : .blocked, open: !walled)
  }
  func progress() -> ScanProgress { ScanProgress(coverage: 0.4) }
  func saved() -> Data { Data([7]) }
}

/// The newest thing the screens were told.
actor Screen {
  func ended() -> Bool { !stage.needsStop && stage.step == 5 }
  private(set) var stage = DroneStage.spin
  private(set) var seen = Set<DroneStage>()
  private(set) var last: MissionDisplay?
  /// How often "Keep below clear" came up, which is how often it is spoken and felt.
  private(set) var asked = 0
  private var watching = false
  /// What was on the screen from the first word of a landing.
  private(set) var landings = [(clear: LandingQuestion?, line: FlightNotice?)]()
  func watch() { watching = true }
  init(_ mission: DroneMission) {
    let displays = mission.displays
    Task { for await value in displays { await self.show(value.display) } }
  }
  private func show(_ value: MissionDisplay) {
    if value.notice == .below && last?.notice != .below { asked += 1 }
    last = value
    if watching && (value.notice == .below || !landings.isEmpty) && value.flow.stage.needsStop {
      landings.append((value.clear, value.line))
    }
    stage = value.flow.stage
    seen.insert(stage)
  }
}

struct Stage {
  let clock: TestClock
  let aircraft: Aircraft
  let guardian: CoreGuard
  let mission: DroneMission
  let screen: Screen
  let journal: FlightJournal

  init(
    flow: DroneFlow, journal: FlightJournal = temporaryJournal(),
    advisor: (any MissionAdvisor)? = nil, preview: (any DronePreview)? = nil, map: TestMap? = nil,
    doors: (any DoorWatch)? = nil, clock: TestClock = TestClock()
  ) {
    self.clock = clock
    aircraft = Aircraft(clock)
    let made = Mutex<CoreGuard?>(nil)
    self.journal = journal
    mission = DroneMission(
      aircraft: aircraft, tracking: aircraft, explorer: aircraft, decoder: aircraft,
      preview: preview, flow: flow, journal: journal, ceiling: 3, advisor: advisor,
      map: map.map { map in { @Sendable in map } }, doors: doors, clock: { [clock] in clock.now },
      guardFactory: { [aircraft, clock] _, controls in
        let guardian = CoreGuard(aircraft, clock, controls)
        made.withLock { $0 = guardian }
        return guardian
      })
    guardian = made.withLock { $0! }
    screen = Screen(mission)
  }

  /// What a person does: slide with the outline of this moment on the screen.
  @discardableResult func slide() async -> Bool {
    await mission.slide(1, shown: await screen.last?.area)
  }

  /// "Clear to land?", looked at long enough to answer it.
  func question() async throws -> LandingQuestion {
    try await pump { await screen.last?.clear != nil }
    try await pump(for: 0.6)
    let question = await screen.last?.clear
    return try #require(question)
  }
  /// `late`: seconds the tap took to get to the mission.
  func tap(_ question: LandingQuestion, late: Double = 0) async -> LandingCheck.Tap {
    await mission.clearToLand(question, pressed: clock.now - late)
  }

  private func wait(_ check: () async -> Bool) async throws {
    let end = ContinuousClock.now + .seconds(20)
    while ContinuousClock.now < end {
      if await check() { return }
      try await Task.sleep(for: .milliseconds(1))
    }
    Issue.record("Nothing came of a report or picture in \(await screen.stage)")
    throw TimedOut()
  }

  /// 40 ms of flight: one report, one picture, each fully handled before time moves again.
  func step(_ only: Telemetry.Flight? = nil, pictures: Bool = true) async throws {
    clock.advance()
    let seen = await guardian.observed
    let steers = await guardian.steers
    let linked = await aircraft.linked
    await aircraft.emit(only)
    if linked {
      try await wait { await guardian.observed > seen }
      if pictures {
        try await wait {
          if await guardian.steers > steers { return true }
          return await screen.ended()
        }
      }
    }
    await guardian.tick()
    try await Task.sleep(for: .milliseconds(2))
  }

  func pump(pictures: Bool = true, line: Int = #line, until check: () async -> Bool) async throws {
    for _ in 0..<2000 {
      try await step(pictures: pictures)
      if await check() { return }
    }
    Issue.record("Timed out in the wait at line \(line)")
    throw TimedOut()
  }
  func pump(for seconds: Double) async throws {
    for _ in 0..<Int(seconds / 0.04) { try await step() }
  }

  func land() async throws {
    await aircraft.ground()
    try await pump { await screen.stage == .swap }
    try await mission.close()
  }
}

func ready(
  _ flow: DroneFlow? = nil, plan: FlightPlan? = nil, advisor: (any MissionAdvisor)? = nil,
  preview: (any DronePreview)? = nil, map: TestMap? = nil, doors: (any DoorWatch)? = nil,
  clock: TestClock = TestClock()
) async throws -> Stage {
  var first = DroneFlow()
  first.start()
  first.mapped()
  let s = Stage(
    flow: flow ?? first, advisor: advisor, preview: preview, map: map, doors: doors, clock: clock)
  await s.mission.connect()
  try await s.pump(pictures: false) { await s.screen.stage == .place }
  let room = try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: [])
  try await s.mission.place(scan: room.scan(launch: testPose), space: room.space,
    plan: plan ?? FlightPlan(.room(room)))
  try await s.pump(for: 0.5)
  return s
}

func flying(
  _ flow: DroneFlow? = nil, plan: FlightPlan? = nil, advisor: (any MissionAdvisor)? = nil,
  preview: (any DronePreview)? = nil, map: TestMap? = nil, doors: (any DoorWatch)? = nil,
  clock: TestClock = TestClock()
) async throws -> Stage {
  let s = try await ready(
    flow, plan: plan, advisor: advisor, preview: preview, map: map, doors: doors, clock: clock)
  try await s.pump { await s.screen.last?.area != nil }
  #expect(await s.slide() == true)
  #expect(await s.aircraft.launches == 1)
  await s.aircraft.fly()
  try await s.pump { await s.screen.stage == .explore }
  try await s.pump { await s.aircraft.moved }
  return s
}

@Test func linkDropRejoinsForLandingOnly() async throws {
  let s = try await flying()
  await s.aircraft.drop()
  try await s.pump { await s.screen.stage == .reconnecting }
  try await s.pump { await s.aircraft.connects == 2 }
  await s.aircraft.forgetMotion()
  let before = await s.aircraft.lands
  try await s.pump { await s.aircraft.lands > before }
  #expect(await s.screen.stage.needsStop)
  #expect(await s.slide() == false)
  await #expect(throws: (any Error).self) { try await s.mission.close() }
  #expect(s.journal.pending() != nil)
  try await s.land()
  #expect(await s.aircraft.launches == 1)
  #expect(await s.aircraft.moved == false)
  #expect(s.journal.pending() == nil)
}

@Test func relaunchWithUnresolvedFlight() async throws {
  let crashed = try await flying()
  let journal = crashed.journal
  let left = try #require(journal.pending())
  let s = Stage(flow: .unresolved(leg: left.leg), journal: journal)
  await s.aircraft.fly()
  await s.aircraft.silence()
  await s.mission.connect()
  try await s.pump(pictures: false) { await s.screen.stage == .unresolved }
  await s.aircraft.answer()
  let before = await s.aircraft.lands
  try await s.pump(pictures: false) { await s.aircraft.lands > before }
  #expect(await s.screen.stage.needsStop)
  #expect(await s.slide() == false)
  #expect(journal.pending() != nil)
  await s.aircraft.ground()
  try await s.pump(pictures: false) { await s.screen.stage == .swap }
  #expect(await s.screen.last?.flow.recovered == true)
  #expect(await s.aircraft.launches == 0)
  #expect(await s.aircraft.moved == false)
  #expect(journal.pending() == nil)
  try await s.mission.close()
  try await crashed.land()
}

@Test func depthSaysHowFarOffItsCameraMayBe() async throws {
  let s = try await flying()
  let depth = try #require(await s.aircraft.depth)
  // Three times the pose's 2 cm.
  #expect(abs((depth.positionBound ?? 0) - 0.06) < 1e-9)
  s.mission.stop()
  try await s.land()
}

@Test func oneFalseGroundReportIsNotLanded() async throws {
  let s = try await flying()
  try await s.step(.grounded)
  try await s.pump(for: 1)
  #expect(await s.screen.seen.contains(.swap) == false)
  #expect(s.journal.pending() != nil)
  s.mission.stop()
  try await s.land()
}

@Test func stopLandsWhileLaunchIsStuck() async throws {
  let s = try await ready()
  await s.aircraft.hold()
  let slide = Task { await s.slide() }
  try await s.pump { await s.aircraft.launches == 1 }
  await s.aircraft.fly()
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  await s.aircraft.release()
  _ = await slide.value
  try await s.pump(for: 0.5)
  #expect(await s.aircraft.moved == false)
  #expect(await s.screen.stage.needsStop)
  try await s.land()
}

@Test func returnBudgetReachesTheGuard() async throws {
  let s = try await flying()
  #expect(await s.aircraft.lands == 0)
  // 90% of 900 s is left. The way home and the reserve together need more.
  await s.aircraft.route(.seconds(700))
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.land()
}

@Test func refusedSlideCanBeRepeated() async throws {
  let s = try await ready()
  await s.aircraft.route(.noKnownWayHome)
  try await s.step()
  #expect(await s.slide() == false)
  #expect(await s.aircraft.launches == 0)
  #expect(s.journal.pending() == nil)
  await s.aircraft.route(.seconds(0))
  try await s.step()
  #expect(await s.slide() == true)
  s.mission.stop()
  await s.aircraft.ground()
  // The guard allows an ignored take-off eight seconds to surprise us.
  try await s.pump(for: 7)
  #expect(await s.screen.stage.needsStop)
  try await s.land()
}

@Test func aSlideWaitsOutAMomentWithoutAPicture() async throws {
  let s = try await ready()
  try await s.pump { await s.screen.last?.canLaunch == true }
  for _ in 0..<20 { s.clock.advance() }
  let slide = Task { await s.slide() }
  try await Task.sleep(for: .milliseconds(150))
  #expect(await s.aircraft.launches == 0)
  let came = Mutex(false)
  Task {
    _ = await slide.value
    came.withLock { $0 = true }
  }
  try await s.pump { came.withLock { $0 } }
  #expect(await slide.value == true)
  #expect(await s.aircraft.launches == 1)
  s.mission.stop()
  await s.aircraft.ground()
  try await s.pump(for: 7)
  try await s.land()
}

@Test func aSlideDoesNotWaitForADroneThatIsGone() async throws {
  let s = try await ready()
  try await s.pump { await s.screen.last?.canLaunch == true }
  for _ in 0..<100 { s.clock.advance() }
  #expect(await s.slide() == false)
  #expect(await s.aircraft.launches == 0)
  try await s.mission.close()
}

@Test func onlyAPersonLandsOnUnclearGround() async throws {
  let s = try await flying()
  #expect(await s.screen.last?.clear == nil)
  await s.aircraft.cover()
  try await s.step()
  s.mission.stop()
  try await s.pump { await s.screen.stage == .obstructed }
  try await s.pump(for: 0.5)
  #expect(await s.aircraft.lands == 0)
  let question = try await s.question()
  #expect(await s.tap(question) == .counts)
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.land()
}

@Test func aFinishedFlightHoversUntilAPersonSaysClear() async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let question = try await s.question()
  #expect(question.first)
  try await s.pump(for: 3)
  #expect(await s.aircraft.lands == 0)
  #expect(await s.guardian.phases.contains(.land) == false)
  #expect(await s.screen.last?.clear == question)
  #expect(await s.screen.stage == .home)
  #expect(await s.screen.last?.line == nil)
  #expect(await s.tap(question) == .counts)
  // The second tap of a double tap, which the guard would take for an order to force it down.
  #expect(await s.tap(question) == .refused)
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.pump { await s.screen.last?.notice == .below }
  #expect(await s.screen.last?.clear == nil)
  #expect(await s.tap(question) == .refused)
  #expect(await s.guardian.heres == 1)
  #expect(await s.aircraft.forced == 0)
  try await s.land()
}

@Test func aLateTapLandsNothing() async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let old = try await s.question()
  try await s.pump(for: 2)
  #expect(await s.tap(old, late: 1.2) == .refused)
  // Nobody answered. The old question is worth nothing, the one that replaced it is.
  try await s.pump { await s.screen.last?.clear.map { $0 != old } == true }
  #expect(await s.tap(old) == .refused)
  #expect(await s.guardian.heres == 0)
  #expect(await s.aircraft.lands == 0)
  let new = try await s.question()
  #expect(!new.first)
  #expect(await s.tap(new) == .counts)
  try await s.land()
}

@Test func aTapAfterStopIsNoAnswerToTheNextQuestion() async throws {
  let s = try await flying()
  await s.aircraft.cover()
  await s.aircraft.finish()
  let old = try await s.question()
  s.mission.stop()
  #expect(await s.tap(old) == .refused)
  try await s.pump { await s.screen.stage == .obstructed }
  #expect(await s.tap(old) == .refused)
  #expect(await s.guardian.heres == 0)
  #expect(await s.aircraft.lands == 0)
  let new = try await s.question()
  #expect(new != old)
  #expect(await s.tap(new) == .counts)
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.land()
}

@Test func aTapWithoutAPositionIsNoAnswer() async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let question = try await s.question()
  await s.aircraft.blindfold(true)
  try await s.step()
  #expect(await s.tap(question) == .held)
  try await s.pump { await s.screen.last?.clear == nil }
  // Past its time without a position the guard comes down by itself, and nobody is asked.
  try await s.pump { await s.aircraft.lands > 0 }
  #expect(await s.screen.last?.clear == nil)
  #expect(await s.screen.last?.line == .below)
  #expect(await s.guardian.heres == 0)
  try await s.land()
}

@Test func aPositionThatDropsOutEverySecondLeavesOneQuestion() async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let question = try await s.question()
  for _ in 0..<7 {
    await s.aircraft.blindfold(true)
    for _ in 0..<5 {
      try await s.step()
      #expect(await s.screen.last?.clear == question)
      #expect(await s.screen.last?.title == "Returning")
    }
    await s.aircraft.blindfold(false)
    for _ in 0..<20 {
      try await s.step()
      #expect(await s.screen.last?.clear == question)
    }
  }
  #expect(await s.tap(question) == .counts)
  try await s.pump { await s.aircraft.lands > 0 }
  #expect(await s.guardian.heres == 1)
  try await s.land()
}

@Test(arguments: [false, true]) func aTapInAGapWaitsForThePosition(stop: Bool) async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let question = try await s.question()
  await s.aircraft.blindfold(true)
  try await s.pump(for: 0.12)
  #expect(await s.tap(question) == .held)
  #expect(await s.tap(question) == .refused)
  try await s.pump(for: 0.12)
  #expect(await s.guardian.heres == 0)
  if stop { s.mission.stop() }
  await s.aircraft.blindfold(false)
  if stop {
    try await s.pump(for: 1)
    #expect(await s.guardian.heres == 0)
  } else {
    try await s.pump { await s.guardian.heres == 1 }
    try await s.pump { await s.aircraft.lands > 0 }
    try await s.pump(for: 1)
    #expect(await s.guardian.heres == 1)
  }
  try await s.land()
}

@Test func waitHoversAndAsksAgainWithoutSayingItAgain() async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let question = try await s.question()
  await s.mission.waitToLand(question)
  #expect(await s.tap(question) == .refused)
  try await s.pump(for: 4)
  #expect(await s.screen.last?.clear == nil)
  let next = try await s.question()
  #expect(next != question && !next.first)
  #expect(await s.aircraft.lands == 0)
  #expect(await s.guardian.heres == 0)
  s.mission.stop()
  try await s.land()
}

@Test(arguments: [false, true]) func theReserveWaitsForNoAnswer(waited: Bool) async throws {
  let s = try await flying()
  await s.aircraft.finish()
  let question = try await s.question()
  if waited { await s.mission.waitToLand(question) }
  await s.aircraft.drain(to: 5)
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.pump { await s.screen.last?.line == .below }
  #expect(await s.screen.last?.clear == nil)
  #expect(await s.tap(question) == .refused)
  #expect(await s.guardian.heres == 0)
  try await s.land()
}

/// Every picture of the screen from the moment the guard comes down has the warning and no question.
@Test func theWarningNeverWaitsForAQuestion() async throws {
  let s = try await flying()
  await s.aircraft.cover()
  await s.guardian.lose(.wayBack)
  let question = try await s.question()
  #expect(await s.screen.stage == .held)
  await s.screen.watch()
  await s.aircraft.drain(to: 5)
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.pump(for: 1)
  let after = await s.screen.landings
  #expect(!after.isEmpty)
  #expect(after.allSatisfy { $0.clear == nil && $0.line == .below })
  #expect(await s.tap(question) == .refused)
  #expect(await s.guardian.heres == 0)
  await s.guardian.lose(nil)
  try await s.land()
}

@Test func aHeldDroneSaysWhyAndLandsWhereAPersonSays() async throws {
  let s = try await flying()
  await s.guardian.lose(.wayBack)
  try await s.pump { await s.screen.stage == .held }
  #expect(await s.screen.last?.flow.title == "Finding the way back")
  let old = try await s.question()
  #expect(await s.aircraft.lands == 0)
  await s.guardian.lose(nil)
  try await s.pump { await s.screen.stage == .explore }
  // The question outlives the hold by a second, in case the hold comes back. A tap in it waits, and
  // without the hold it does nothing.
  #expect(await s.screen.last?.clear == old)
  #expect(await s.tap(old) == .held)
  try await s.pump(for: LandingCheck.gap + 0.2)
  #expect(await s.screen.last?.clear == nil)
  #expect(await s.screen.stage == .explore)
  #expect(await s.guardian.heres == 0)
  #expect(await s.aircraft.lands == 0)
  await s.guardian.lose(.wayBack)
  let question = try await s.question()
  #expect(question != old)
  #expect(await s.tap(question) == .counts)
  try await s.pump { await s.aircraft.lands > 0 }
  await s.guardian.lose(nil)
  try await s.land()
}

@Test func aLostPositionAsksForClearGroundUntilItIsBack() async throws {
  let s = try await flying()
  #expect(await s.screen.last?.notice == nil)
  await s.aircraft.blindfold(true)
  try await s.pump { await s.screen.last?.notice == .below }
  #expect(await s.aircraft.lands == 0)
  await s.aircraft.blindfold(false)
  try await s.pump { await s.screen.last?.notice == nil }
  try await s.pump { await s.screen.stage == .explore }
  #expect(await s.aircraft.lands == 0)
  #expect(await s.screen.asked == 1)
  s.mission.stop()
  try await s.land()
}

@Test func aLandingAsksOnceUntilTouchdown() async throws {
  let s = try await flying()
  await s.aircraft.blindfold(true)
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.pump(for: 1)
  #expect(await s.screen.last?.notice == .below)
  try await s.land()
  #expect(await s.screen.last?.notice == nil)
  #expect(await s.screen.asked == 1)
}

@Test func stopWorksUnderTheLine() async throws {
  let s = try await flying()
  await s.aircraft.blindfold(true)
  try await s.pump { await s.screen.last?.notice == .below }
  #expect(await s.aircraft.lands == 0)
  await s.aircraft.blindfold(false)
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  #expect(await s.screen.last?.notice == .below)
  #expect(await s.screen.asked == 1)
  try await s.land()
  #expect(await s.screen.last?.notice == nil)
}

@Test func theGuardHearsWhichPixelsEachPictureHad() async throws {
  let s = try await flying()
  try await s.pump(for: 1)
  let live = await s.guardian.marks.suffix(20)
  #expect(live.count == 20)
  #expect(zip(live, live.dropFirst()).allSatisfy { $0.time < $1.time && $0.mark != $1.mark })
  await s.aircraft.freeze()
  try await s.pump(for: 1)
  // Later and later times, and still the one picture.
  let stuck = await s.guardian.marks.suffix(20)
  #expect(zip(stuck, stuck.dropFirst()).allSatisfy { $0.time < $1.time && $0.mark == $1.mark })
  s.mission.stop()
  try await s.land()
}

@Test func aRefusedMoveIsNotAskedForAgain() async throws {
  let s = try await flying()
  try await s.pump(for: 1)
  #expect(await s.aircraft.wishes.last?.x == 0.2)
  #expect(await s.aircraft.heard.last == .explorer)
  await s.aircraft.wall()
  try await s.pump { await s.aircraft.heard.last == .blocked }
  let refused = await s.aircraft.wishes.count
  try await s.pump { await s.aircraft.wishes.count > refused + 1 }
  #expect(await s.aircraft.wishes.last?.x == 0)
  s.mission.stop()
  try await s.land()
}

/// As in tools/drone/e2e: the depth, then the explorer, the guard, and the guard's word back.
@Test func everyPictureGoesThroughTheLoopInTheSameOrder() async throws {
  let s = try await flying()
  try await s.pump(for: 0.2)
  s.clock.calls.withLock { $0.removeAll() }
  try await s.pump(for: 1)
  let calls = s.clock.calls.withLock { Array($0.drop { $0 != "track" }) }
  let loop = ["track", "observe", "order", "steer", "decide", "heard"]
  #expect(calls.count >= 20 * loop.count)
  for (i, call) in calls.enumerated() { #expect(call == loop[i % loop.count], "\(i)") }
  s.mission.stop()
  try await s.land()
}

@Test func aRoughPositionMeasuresNothing() async throws {
  let s = try await flying()
  await s.aircraft.blur(true)
  try await s.pump(for: 0.2)
  s.clock.calls.withLock { $0.removeAll() }
  try await s.pump(for: 0.4)
  let calls = s.clock.calls.withLock { $0 }
  #expect(calls.contains("order") && !calls.contains("observe"))
  await s.aircraft.blur(false)
  try await s.pump(for: 0.4)
  #expect(s.clock.calls.withLock { $0.contains("observe") })
  s.mission.stop()
  try await s.land()
}

@Test func theWayHomeComesWithItsOwnPictureOrNotAtAll() async throws {
  let s = try await flying()
  try await s.pump(for: 0.4)
  let now = await s.guardian.route
  #expect(now.quote?.time == now.picture && now.quote?.landingSeconds == 2)
  // No position, so no wish and no way home from an older one.
  await s.aircraft.blindfold(true)
  try await s.pump(for: 0.2)
  #expect(await s.guardian.route.quote == nil)
  await s.aircraft.blindfold(false)
  s.mission.stop()
  try await s.land()
}

@Test func oneStepInOnePixelIsAnotherPicture() {
  // 64 by 35 pixels and then 3 more columns, so that whole and partial groups are both tried.
  for width in [64, 67] {
    var frame = CameraFrame(
      time: 1, width: width, height: 35,
      luma: (0..<width * 35).map { UInt8(truncatingIfNeeded: $0 / 7) }, lens: testLens)
    let first = PictureMark.of(frame)
    frame.time = 2
    #expect(PictureMark.of(frame) == first)
    // The least a hover can differ by: one pixel, one step. All of them, one after the other.
    var last = first
    for i in frame.luma.indices {
      frame.luma[i] ^= 1
      let next = PictureMark.of(frame)
      #expect(next != last)
      last = next
    }
  }
}

@Test func onlyTheOutlineOnTheScreenCanFly() async throws {
  let s = try await ready()
  let shown = try #require(await s.screen.last?.area)
  #expect(shown.draft.mayFly.first?.outline.count == 4)
  #expect(await s.mission.slide(1, shown: nil) == false)
  // Another guard's outline, though it looks the same.
  let other = try await ready()
  #expect(await s.mission.slide(1, shown: await other.screen.last?.area) == false)
  try await other.mission.close()
  // Presented again within the minute, so an old picture of it no longer counts.
  try await s.pump { await s.screen.last?.area !== shown }
  #expect(await s.mission.slide(1, shown: shown) == false)
  #expect(await s.aircraft.launches == 0)
  #expect(await s.aircraft.area == nil)
  #expect(s.journal.pending() == nil)
  #expect(await s.slide() == true)
  #expect(await s.aircraft.area?.isConfirmed == true)
  await s.aircraft.fly()
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.land()
}

@Test func anOldYesDoesNotFly() async throws {
  let s = try await ready()
  await s.aircraft.route(.noKnownWayHome)
  try await s.step()
  #expect(await s.slide() == false)
  await s.aircraft.route(.seconds(0))
  try await s.pump(pictures: false) { await s.screen.stage == .missing }
  #expect(await s.slide() == false)
  #expect(await s.aircraft.launches == 0)
  try await s.mission.close()
}

/// The one test on FlightGuard itself. It reads the system clock, so a stalled machine gets another try.
@Test(arguments: [ReturnBudget.seconds(0), .noKnownWayHome])
func flightGuardAsksForAWayHome(home: ReturnBudget) async throws {
  let aircraft = Aircraft(TestClock())
  let controls = MissionControls.app(ceiling: 3)
  let safety: any MissionGuard = FlightGuard.app(drone: aircraft, controls: controls)
  let draft = FlightPlan(
    .room(try SpinRoom(mesh: testBox(), centre: World(0, 1.5, 0), frames: []))
  ).draft
  let shown = try #require(await safety.previewMission(draft))
  #expect(await safety.confirmByPersonPress(shown, current: draft, using: controls) != nil)
  var reason = ""
  for _ in 0..<400 where !["noWayHome", "started"].contains(reason) {
    try await Task.sleep(for: .milliseconds(40))
    let now = ProcessInfo.processInfo.systemUptime
    var report = sample(now)
    report.attitude = .zero
    await safety.observe(report)
    await safety.steer(
      FlightOrder(
        FlightWish(phase: .hover), space: Room(below: .clear(surfaceHeight: 0, seenAt: now)),
        home: home), pose: estimate(now), at: now, mark: UInt64(now * 1000))
    do {
      try await safety.launch()
      reason = "started"
    } catch DroneFailure.refused(let why) { reason = why }
  }
  #expect(reason == (home == .noKnownWayHome ? "noWayHome" : "started"))
}

/// Waiting for the plan starved the guard of positions, and it landed.
@Test func theDroneHoldsItsPlaceWhileThePlanTakesLong() async throws {
  let s = try await flying()
  await s.aircraft.ponder(.milliseconds(300))
  let before = await s.aircraft.wishes.count
  for _ in 0..<100 {
    try await s.step()
    if await s.aircraft.wishes.count > before + 1 { break }
    #expect(await s.screen.stage == .explore)
  }
  #expect(await s.aircraft.lands == 0)
  try await s.pump(for: 1)
  #expect(await s.screen.stage == .explore)
  #expect(await s.aircraft.wishes.count > before + 10)
  s.mission.stop()
  try await s.land()
}
