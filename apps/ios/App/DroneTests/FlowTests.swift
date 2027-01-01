import DroneKit
import Foundation
import Testing

@testable import DroneSupport

func sample(_ time: Double, _ flight: Telemetry.Flight = .grounded) -> Telemetry {
  Telemetry(
    receivedAt: time, flight: flight, motorsOn: flight != .grounded, batteryPercent: 90,
    height: flight == .grounded ? 0 : 1, velocity: .zero)
}
func estimate(_ time: Double) -> PoseEstimate {
  PoseEstimate(
    time: time, state: .locked, body: testPose, camera: testPose, error: 0.02, confidence: 0.9)
}
func placedFlow() -> DroneFlow {
  var f = DroneFlow()
  f.start()
  f.mapped()
  f.pair()
  f.link(.confirmOnDrone)
  f.link(.joining)
  f.link(.ready)
  f.placed()
  return f
}

@Test func evidenceBeforeFlight() {
  var f = placedFlow()
  #expect(f.slide(1, now: 1) == false)
  #expect(f.receive(sample(.nan), now: 1) == false)
  #expect(f.receive(sample(2), now: 1) == false)
  #expect(f.receive(sample(1), now: 1) == true)
  #expect(f.slide(0.93, now: 1) == false)
  #expect(f.slide(.nan, now: 1) == false)
  #expect(f.slide(1, now: 2) == false)
  #expect(f.receive(sample(2), now: 2) == true)
  #expect(f.slide(1, now: 2) == true)
  f.tracked(estimate(2), phase: .explore, now: 2)
  #expect(f.stage == .launch && f.stage.needsStop)
  f.receive(sample(2.1), now: 2.1)
  #expect(f.stage == .launch)
  f.receive(sample(2.2, .flying), now: 2.2)
  #expect(f.stage == .explore)
  #expect(f.receive(sample(2.1), now: 2.2) == false)
  f.refresh(now: 3)
  #expect(f.stage == .lost)
  f.stop()
  f.tracked(estimate(3.1), phase: .explore, now: 3.1)
  f.receive(sample(3.2, .flying), now: 3.2)
  #expect(f.stage == .stop)
  f.receive(sample(3.3, .landing), now: 3.3)
  #expect(f.stage == .land && f.stage.needsStop)
  f.receive(sample(3.4), now: 3.4)
  #expect(f.stage == .land)
  #expect(f.landed(now: 3.4) == true)
  #expect(f.stage == .swap && !f.stage.needsStop)
  f.swap(Data([42]))
  f.pair()
  #expect(f.resume == Data([42]) && f.leg == 1 && f.stage == .searching)
}

@Test func lostLinkAndEarlyStop() {
  var f = placedFlow()
  f.receive(sample(0), now: 0)
  #expect(f.slide(1, now: 0) == true)
  f.link(.lost("offline"))
  #expect(f.stage == .reconnecting && f.stage.needsStop)
  f.link(.joining)
  #expect(f.stage == .reconnecting)
  f.receive(sample(0.1), now: 0.1)
  #expect(f.stage == .stop)
  f.copy()
  f.saved()
  #expect(f.stage.needsStop)
  f.receive(sample(8), now: 8)
  #expect(f.landed(now: 9) == false)
  #expect(f.landed(now: 8) == true)
  f.copy()
  f.failed()
  #expect(f.stage == .retry)
  f.copy()
  f.copied()
  f.saved()
  #expect(f.stage == .done)
}

@Test func droneIsOptIn() throws {
  let name = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: name))
  defer { defaults.removePersistentDomain(forName: name) }
  #expect(!DroneEntry.visible(in: defaults, recording: false))
  defaults.set(true, forKey: "drone")
  #expect(DroneEntry.visible(in: defaults, recording: false))
  #expect(!DroneEntry.visible(in: defaults, recording: true))
  #if DEBUG
    #expect(DroneEntry.launch(["--drone"]))
  #else
    #expect(!DroneEntry.launch(["--drone"]))
  #endif
}

@Test func stalePrelaunchMotionCannotAdvance() {
  var flow = placedFlow()
  flow.receive(sample(1), now: 1)
  #expect(flow.slide(1, now: 1.4) == true)
  #expect(flow.receive(sample(1.3, .flying), now: 1.45) == false)
  flow.receive(sample(1.5), now: 1.5)
  #expect(flow.stage == .launch)
  flow.receive(sample(1.6, .flying), now: 1.6)
  var bad = estimate(1.6)
  bad.confidence = .nan
  flow.tracked(bad, phase: .explore, now: 1.6)
  #expect(flow.stage == .lost && flow.stage.needsStop)
}

@Test func conflictingGroundEvidenceKeepsStopVisible() {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  #expect(f.slide(1, now: 1) == true)
  f.receive(sample(1.1, .flying), now: 1.1)
  for (i, h) in [Double.nan, 1.0, 0, 0].enumerated() {
    var t = sample(2 + Double(i))
    t.height = h
    if i == 2 { t.velocity = World(1, 0, 0) }
    if i == 3 { t.velocity = nil }
    f.receive(t, now: t.receivedAt)
    #expect(f.landed(now: t.receivedAt) == false)
    #expect(f.stage.needsStop)
  }
  f.receive(sample(6), now: 6)
  #expect(f.landed(now: 6) == true)
  #expect(f.stage == .swap)
}

@Test func safetyChangeWithoutNewMotion() {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  #expect(f.slide(1, now: 1) == true)
  var t = sample(1.1, .flying)
  f.receive(t, now: 1.1)
  f.tracked(estimate(1.1), phase: .explore, now: 1.1)
  #expect(f.stage == .explore)
  #expect(f.receive(t, now: 1.2) == false)
  t.landingDemanded = true
  #expect(f.receive(t, now: 1.2) == true)
  #expect(f.stage == .land)
}

@Test func weakLockIsNoLock() {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  #expect(f.slide(1, now: 1) == true)
  f.receive(sample(1.1, .flying), now: 1.1)
  var pose = estimate(1.1)
  pose.confidence = 0.5
  f.tracked(pose, phase: .explore, now: 1.1)
  #expect(f.stage == .lost)
}

@Test func helpIsAskedOnlyWhileHovering() {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  #expect(f.slide(1, now: 1) == true)
  var t = sample(2, .flying)
  t.velocity = World(0, -0.3, 0)
  f.receive(t, now: 2)
  f.stop()
  f.heed(landing: true, help: .below, now: 2)
  t.receivedAt = 3
  f.receive(t, now: 3)
  f.heed(landing: true, help: .below, now: 3)
  #expect(f.stage == .stop)
  for i in 0..<3 {
    let now = 4 + 0.3 * Double(i)
    f.receive(sample(now, .flying), now: now)
    f.heed(landing: true, help: .below, now: now)
  }
  #expect(f.stage == .obstructed && f.stage.needsStop)
  f.heed(landing: true, help: nil, now: 4.6)
  #expect(f.stage == .stop)
}

@Test func helpWithoutALandingComesAndGoes() {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  #expect(f.slide(1, now: 1) == true)
  for i in 0..<3 {
    let now = 2 + 0.3 * Double(i)
    f.receive(sample(now, .flying), now: now)
    f.heed(landing: false, help: .wayBack, now: now)
  }
  #expect(f.stage == .held && f.stage.needsStop && f.stage.waitsForPerson)
  #expect(f.title == "Finding the way back")
  // The guard found a way: the flight goes on as if nothing happened.
  f.heed(landing: false, help: nil, now: 2.7)
  #expect(f.stage != .held && f.stage != .stop && f.help == nil)
  f.receive(sample(3, .flying), now: 3)
  #expect(f.stage != .stop)
}

@Test(arguments: [
  (FlightGuardCore.HelpReason.landingSiteUnverified, FlightHelp.below), (.noSafeDiversion, .spot),
  (.reentryBlocked, .edge), (.descentStalled, .below),
])
func everyHelpHasFewWords(reason: FlightGuardCore.HelpReason, help: FlightHelp) {
  #expect(FlightHelp(reason) == help && help.rawValue.count <= 20)
}

private struct NoBLE: Neo2BLE {
  func open() async throws -> AsyncStream<Data> { throw DroneFailure.notConnected }
  func write(_ message: Data) async throws { throw DroneFailure.notConnected }
  func close() async {}
}
private struct NoUDP: Neo2UDP {
  func join(ssid: String, passphrase: String) async throws { throw DroneFailure.notConnected }
  func open(host: String, port: UInt16) async throws -> AsyncStream<Data> {
    throw DroneFailure.notConnected
  }
  func send(_ datagram: Data) async throws { throw DroneFailure.notConnected }
  func close() async {}
}

/// The very drone the camera screen connects to.
@Test func aRealDroneIsShownLockedUntilItsBenchTestsArePassed() {
  let real = Neo2Drone(ble: NoBLE(), udp: NoUDP()).profile
  #expect(!real.simulated && real.proven.isEmpty)
  #expect(DroneEntry.readyTitle(real, canLaunch: false) == "Flight locked")
  // Not even a screen that thinks it may launch says anything else.
  #expect(DroneEntry.readyTitle(real, canLaunch: true) == "Flight locked")
  #expect(DroneEntry.readyTitle(testProfile, canLaunch: true) == "Ready")
  #expect(DroneEntry.readyTitle(testProfile, canLaunch: false) == "Locking on")
}

@Test func theLockedScreenNamesEveryMeasurementTheGuardStillWants() {
  var real = testProfile
  #expect(DroneEntry.missing(real).isEmpty)
  real.simulated = false
  #expect(DroneEntry.missing(real).count == FlightGuardCore.requiredProof.count)
  #expect(DroneEntry.missing(real).contains("GPS") && DroneEntry.missing(real).contains("Link loss"))
  #expect(DroneEntry.missing(real).contains("Spin match"))
  real.proven = FlightGuardCore.requiredProof
  #expect(DroneEntry.missing(real).isEmpty)
  // A test the guard adds later needs nothing here.
  let more = FlightGuardCore.requiredProof.union(["hold-time"])
  #expect(DroneEntry.missing(real, of: more) == ["Hold time"])
  // The bench test alone is not enough: the numbers have to be in the profile too.
  real.lens.calibrated = false
  real.fullStick = nil
  #expect(DroneEntry.missing(real) == ["Lens", "Sticks"])
}

@Test func theLineBelowTheDroneComesOnceAndGoesWithItsReason() {
  #expect(FlightNotice.below.rawValue == "Keep below clear")
  var line = NoticeLine()
  let lost = GuardStatus(notice: .below)
  // Nothing was lost during a take-off, however long the first position takes. A landing still asks.
  line.hear(lost, now: 0)
  line.hear(lost, now: 0.9)
  #expect(line.shown == nil)
  var unplaced = line
  unplaced.hear(GuardStatus(notice: .below, landing: true), now: 0.9)
  #expect(unplaced.shown == .below)
  line.hear(GuardStatus(placed: true), now: 0.95)
  // One late picture says nothing.
  line.hear(lost, now: 1)
  line.hear(GuardStatus(), now: 1.1)
  line.hear(lost, now: 1.4)
  line.hear(lost, now: 1.8)
  #expect(line.shown == nil)
  line.hear(lost, now: 1.9)
  #expect(line.shown == .below)
  // Nor does one good picture take it away, and come back as a second line.
  line.hear(GuardStatus(), now: 2)
  line.hear(lost, now: 2.2)
  line.hear(GuardStatus(), now: 2.6)
  #expect(line.shown == .below)
  line.hear(GuardStatus(), now: 3.1)
  #expect(line.shown == nil)
  // A landing is said at once, instead of the window, and ends with the guard's touchdown.
  line.hear(GuardStatus(notice: .window), now: 4)
  #expect(line.shown == .window)
  line.hear(GuardStatus(notice: .below, landing: true), now: 4.1)
  #expect(line.shown == .below)
  line.hear(GuardStatus(landed: true), now: 4.2)
  #expect(line.shown == nil)
}

private func over(
  _ x: Double?, wanted: Bool = true, low: Bool = false, stops: Int = 0
) -> LandingCheck.Sight {
  LandingCheck.Sight(finished: wanted, low: low, place: x.map { World($0, 1, 0) }, stops: stops)
}

/// A question asked at 10 s over x = 0.
private func asked() throws -> (check: LandingCheck, question: LandingQuestion) {
  var check = LandingCheck()
  let used = check.look(over(0), now: 10)
  #expect(!used)
  let question = try #require(check.question)
  return (check, question)
}

@Test func aTapCountsOnceForOneMomentAndOnePlace() throws {
  let (start, question) = try asked()
  #expect(question.first)
  func tap(
    _ sight: LandingCheck.Sight, pressed: Double, now: Double? = nil
  ) -> LandingCheck.Tap {
    var check = start
    let first = check.clear(question, pressed: pressed, sight, now: now ?? pressed)
    let second = check.clear(question, pressed: pressed, sight, now: now ?? pressed)
    #expect(second == .refused)
    return first
  }
  #expect(tap(over(0.2), pressed: 12) == .counts)
  // Given in advance, before anyone can have looked.
  #expect(tap(over(0), pressed: 10.3) == .refused)
  #expect(tap(over(0), pressed: 12, now: 13.1) == .refused)
  #expect(tap(over(0), pressed: 12, now: 11.9) == .refused)
  #expect(tap(over(0), pressed: 20.1) == .refused)
  #expect(tap(over(0.31), pressed: 12) == .refused)
  #expect(tap(over(0, stops: 1), pressed: 12) == .refused)
  // Without a position it never counts at once: held in a short gap, nothing in a long one.
  #expect(tap(over(nil), pressed: 10.9) == .held)
  #expect(tap(over(nil), pressed: 11.1) == .refused)
}

@Test func aYesIsNotKeptForTheNextQuestion() throws {
  var (check, first) = try asked()
  let taken = check.clear(first, pressed: 11, over(0), now: 11)
  #expect(taken == .counts)
  // Time to start coming down before anything is asked again.
  _ = check.look(over(0), now: 13.9)
  #expect(check.question == nil)
  _ = check.look(over(0), now: 14)
  let second = try #require(check.question)
  #expect(second != first && second.first)
  let again = check.clear(first, pressed: 14.6, over(0), now: 14.6)
  #expect(again == .refused && check.question == second)
}

@Test func aQuestionRenewsInPlaceAndMovesWithTheDrone() throws {
  var (check, first) = try asked()
  _ = check.look(over(0), now: 20)
  #expect(check.question == first)
  _ = check.look(over(0), now: 20.1)
  let renewed = try #require(check.question)
  #expect(renewed != first && !renewed.first)
  // The words never left the screen, so this tap is not too early.
  let taken = check.clear(renewed, pressed: 20.2, over(0), now: 20.2)
  #expect(taken == .counts)
  (check, first) = try asked()
  _ = check.look(over(1), now: 12)
  let there = try #require(check.question)
  let hasty = check.clear(there, pressed: 12.2, over(1), now: 12.2)
  #expect(hasty == .refused && there != first)
}

@Test func aDroneThatAsksJustAboveTheGroundNeedsNoPosition() throws {
  var check = LandingCheck()
  _ = check.look(over(nil), now: 10)
  #expect(check.question == nil)
  _ = check.look(over(nil, low: true), now: 10)
  let question = try #require(check.question)
  let taken = check.clear(question, pressed: 11, over(nil, low: true), now: 11)
  #expect(taken == .counts)
}

@Test func shortGapsKeepTheQuestionAndALongOneEndsIt() throws {
  var (check, question) = try asked()
  // 0.2 s without a position in every second.
  for i in 1...90 {
    _ = check.look(over(i % 10 < 2 ? nil : 0), now: 10 + Double(i) / 10)
    #expect(check.question == question)
  }
  let taken = check.clear(question, pressed: 19, over(0), now: 19)
  #expect(taken == .counts)

  (check, question) = try asked()
  _ = check.look(over(nil), now: 11)
  #expect(check.question == question)
  _ = check.look(over(nil), now: 11.1)
  #expect(check.question == nil)
  _ = check.look(over(0), now: 11.2)
  #expect(check.question != nil && check.question != question)

  // The second counts from the picture, not from when its position got too old to use.
  (check, question) = try asked()
  var late = over(0)
  late.placedAt = 10.5
  _ = check.look(late, now: 11)
  _ = check.look(over(nil), now: 11.6)
  #expect(check.question == nil)
}

@Test func aMoveDuringAGapEndsTheQuestion() throws {
  var (check, question) = try asked()
  _ = check.look(over(nil), now: 10.2)
  _ = check.look(over(0.31), now: 10.4)
  #expect(check.question != question)
  (check, question) = try asked()
  _ = check.look(over(nil), now: 10.2)
  _ = check.look(over(0.29), now: 10.4)
  #expect(check.question == question)
}

@Test func aWishOrHelpThatBlinksKeepsTheQuestionButNoTapCountsWithoutIt() throws {
  var (check, question) = try asked()
  _ = check.look(over(0, wanted: false), now: 10.5)
  #expect(check.question == question)
  let tap = check.clear(question, pressed: 10.6, over(0, wanted: false), now: 10.6)
  #expect(tap == .held)
  let back = check.look(over(0), now: 10.8)
  #expect(back)

  // The guard waits over unclear ground, and for a moment does not say so.
  var stuck = over(0, wanted: false)
  stuck.waits = true
  check = LandingCheck()
  _ = check.look(stuck, now: 10)
  question = try #require(check.question)
  stuck.waits = false
  _ = check.look(stuck, now: 10.6)
  #expect(check.question == question)
  _ = check.look(stuck, now: 11.1)
  #expect(check.question == nil)

  // The same question, and the guard comes down by itself: gone at once.
  stuck.waits = true
  check = LandingCheck()
  _ = check.look(stuck, now: 10)
  #expect(check.question != nil)
  stuck.landing = true
  _ = check.look(stuck, now: 10)
  #expect(check.question == nil)

  // A landing the guard begins by itself is no gap.
  (check, question) = try asked()
  var forced = over(0)
  forced.landing = true
  _ = check.look(forced, now: 10.1)
  #expect(check.question == nil)
  (check, question) = try asked()
  var ended = over(0)
  ended.ended = true
  _ = check.look(ended, now: 10.1)
  #expect(check.question == nil)
}

@Test func aHeldTapCountsOnlyInTimeAndInPlace() throws {
  /// A tap at 10.6 in a gap that began at 10, arriving at `arrived`, then what came next.
  func held(
    _ next: LandingCheck.Sight, now: Double, arrived: Double = 10.7, wait: Bool = false
  ) throws -> Bool {
    var (check, question) = try asked()
    _ = check.look(over(0), now: 10.5)
    let tap = check.clear(question, pressed: 10.6, over(nil), now: arrived)
    #expect(tap == .held)
    let second = check.clear(question, pressed: 10.65, over(nil), now: arrived)
    #expect(second == .refused)
    if wait { check.wait(question, now: arrived) }
    let blind = check.look(over(nil), now: arrived)
    #expect(!blind)
    let counts = check.look(next, now: now)
    let again = check.look(next, now: now)
    #expect(!again)
    return counts
  }
  let good = try held(over(0.2), now: 10.9)
  #expect(good)
  // Arrival and holding share one second. They don't add up to two.
  let slow = try held(over(0), now: 11.7, arrived: 11.4)
  #expect(!slow)
  let elsewhere = try held(over(0.31), now: 10.9)
  let stopped = try held(over(0, stops: 1), now: 10.9)
  let waited = try held(over(0), now: 10.9, wait: true)
  let low = try held(over(nil, low: true), now: 10.9)
  let unwanted = try held(over(0, wanted: false), now: 10.9)
  #expect(!elsewhere && !stopped && !waited && !low && !unwanted)
}

@Test func theTitleStaysUnderAQuestion() {
  var display = MissionDisplay(flow: .unresolved(leg: 0))
  let before = display.title
  display.clear = LandingQuestion(id: 1, first: true)
  display.settleTitle()
  display.flow.link(.ready)
  display.settleTitle()
  #expect(display.flow.title != before && display.title == before)
  display.clear = nil
  display.settleTitle()
  #expect(display.title == display.flow.title)
}

@Test func oneLineAboutTheGroundIsEnough() {
  var display = MissionDisplay(flow: .unresolved(leg: 0))
  display.notice = .below
  #expect(display.line == .below)
  display.flow.link(.ready)
  let now = 2.0
  let sent = Telemetry(
    receivedAt: now, flight: .landing, motorsOn: true, batteryPercent: 80, height: 1,
    velocity: .zero)
  let heard = display.flow.receive(sent, now: now)
  #expect(heard)
  for t in [2.0, 2.3, 2.5] { display.flow.heed(landing: true, help: .below, now: t) }
  #expect(display.flow.title == "Not clear below")
  // A landing that asks nobody still warns. The question takes the place of the line.
  #expect(display.line == .below)
  display.clear = LandingQuestion(id: 1, first: true)
  #expect(display.line == nil && display.notice == .below)
}

@Test @MainActor func cameraDroneWorkRequiresOptInAndAnIdleTap() throws {
  let name = UUID().uuidString
  let defaults = try #require(UserDefaults(suiteName: name))
  defer { defaults.removePersistentDomain(forName: name) }
  var idle = true
  var opened = 0
  func action() -> (@MainActor () -> Void)? {
    DroneEntry.cameraAction(in: defaults, available: { idle }) { opened += 1 }
  }
  #expect(action() == nil)
  defaults.set(true, forKey: DroneEntry.key)
  let tap = try #require(action())
  #expect(opened == 0)
  idle = false
  #expect(action() == nil)
  tap()
  idle = true
  defaults.set(false, forKey: DroneEntry.key)
  #expect(action() == nil)
  tap()
  #expect(opened == 0)
  defaults.set(true, forKey: DroneEntry.key)
  action()?()
  #expect(opened == 1)
}

/// In the air and exploring at 2 s.
private func exploring() -> DroneFlow {
  var f = placedFlow()
  f.receive(sample(1), now: 1)
  _ = f.slide(1, now: 1)
  f.receive(sample(2, .flying), now: 2)
  f.tracked(estimate(2), phase: .explore, now: 2)
  return f
}

@Test func theTitleStaysWhileItHoversBetweenMoves() {
  var f = exploring()
  for i in 1...60 {
    let now = 2 + Double(i) * 0.05
    f.receive(sample(now, .flying), now: now)
    f.tracked(estimate(now), phase: i % 10 == 0 ? .explore : .hover, now: now)
    #expect(f.title == "Exploring")
  }
  #expect(f.stage == .explore)
  f.receive(sample(5.1, .flying), now: 5.1)
  f.tracked(estimate(5.1), phase: .goHome, now: 5.1)
  #expect(f.title == "Returning")
}

@Test(arguments: [PoseEstimate.State.searching, .lost])
func aMissingPositionIsSaidAfterASecond(state: PoseEstimate.State) {
  var f = exploring()
  func look(_ now: Double, _ pose: PoseEstimate) {
    f.receive(sample(now, .flying), now: now)
    f.tracked(pose, phase: .hover, now: now)
  }
  func blind(_ now: Double) { look(now, PoseEstimate(time: now, state: state)) }
  // It blinks: 0.9 s without one, then one picture with it.
  for start in [2.0, 3.0, 4.0] {
    for i in 1...10 { blind(start + Double(i) * 0.09) }
    #expect(f.title == "Exploring")
    look(start + 0.95, estimate(start + 0.95))
  }
  for i in 0...10 { blind(5 + Double(i) * 0.1) }
  #expect(f.title == "Exploring")
  blind(6.1)
  #expect(f.title == (state == .lost ? "Lock lost" : "Locking on") && f.shown == f.stage)
  look(6.2, estimate(6.2))
  #expect(f.title == "Exploring")
}

@Test func aLandingNeverWaitsForTheTitle() {
  var f = exploring()
  f.tracked(PoseEstimate(time: 2.1, state: .lost), phase: .hover, now: 2.1)
  #expect(f.stage == .lost && f.title == "Exploring")
  f.heed(landing: true, help: nil, now: 2.1)
  #expect(f.shown == f.stage && f.title != "Exploring")
  f = exploring()
  f.stop()
  #expect(f.title == "Stopping")
}
