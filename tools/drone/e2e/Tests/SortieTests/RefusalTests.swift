import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore
@testable import Sortie

@Test func flightDepthMustCarryItsPoseUncertaintyToTheExplorer() throws {
  let site = try Site("home")
  let frame = site.world.render(camera: site.world.launch, width: 96, height: 54, time: 1)
  let pose = PoseEstimate(
    time: 1, state: .locked, body: site.world.launch, camera: site.world.launch, error: 0.08,
    confidence: 0.9)
  // A navigation lock may be too broad for mapping even if it has a camera.
  var broad = pose
  broad.error = 0.10
  #expect(FlightSample.registered(broad, frame: frame.picture))
  #expect(FlightSample.registeredDepth(frame.depth, pose: broad, frame: frame.picture) == nil)
  broad = pose
  broad.source = .gps
  #expect(FlightSample.registeredDepth(frame.depth, pose: broad, frame: frame.picture) == nil)
  var d = frame.depth
  d.positionBound = nil
  let stamped = try #require(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture))
  #expect(stamped.positionBound == pose.positionBound(age: 0))
  d.positionBound = 0.43
  #expect(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture)?.positionBound == 0.43)
  d.positionBound = .nan
  #expect(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture) == nil)
  d.positionBound = nil
  d.time = 1.1
  #expect(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture) == nil)
  d.time = 1
  d.camera.position.x += 1
  #expect(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture) == nil)
  d.camera = site.world.launch
  d.lens.fx *= 0.5
  #expect(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture) == nil)
  d.lens = frame.picture.lens
  var invalid = pose
  invalid.time = 0.9
  #expect(!FlightSample.registered(invalid, frame: frame.picture))
  invalid = pose
  invalid.body?.position.y = 10_001
  #expect(!FlightSample.registered(invalid, frame: frame.picture))
  d.width = Int.max
  #expect(FlightSample.registeredDepth(d, pose: pose, frame: frame.picture) == nil)
  d.width = frame.depth.width
  var weak = pose
  weak.state = .weak
  #expect(FlightSample.registeredDepth(d, pose: weak, frame: frame.picture) == nil)
}

@Test func signedLatticeTestsAllAxesEdgesAndCorners() {
  let directions = OptionsAudit.neighbours
  #expect(directions.count == 26 && Set(directions).count == 26)
  #expect(directions.allSatisfy { abs($0.norm - 1) < 1e-12 && directions.contains(-$0) })
}

@Test func captureAirAtTheSameVoxels() async throws {
  let site = try Site("home")
  let explorer = DroneExplorer()
  let scan = site.spin()
  try await explorer.begin(
    scan: scan, space: site.world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = await explorer.freeSpace()
  let audit = Audit()
  audit.begin(map)
  var p = scan.launch
  p.position.y += 1
  var estimate = PoseEstimate(
    time: 2, state: .locked, body: p, camera: p, error: 0.02, confidence: 0.9)
  let air = try #require(audit.air(estimate, map))
  #expect(air.open == air.spin && air.open == air.retained && air.open.allSatisfy { $0 > 0 })
  estimate.state = .lost
  #expect(audit.air(estimate, map) == nil)
}

@Test func watchdogTicksNeverAskForANewGoalOrRefreshAStalePicture() async throws {
  let map = await DroneExplorer().freeSpace()
  try checkOrders(map)
}

// Keep the aligned pose and the inout order out of Swift 6.2's async frame.
@inline(never)
private func checkOrders(_ map: any FreeSpace) throws {
  let site = try Site("home")
  var order = PhoneOrder()
  var t = Telemetry(receivedAt: 1, flight: .grounded)
  let p = PoseEstimate(
    time: 1, state: .locked, body: site.world.launch, error: 0.02, confidence: 0.9)
  var asked = 0
  let move = FlightWish(phase: .explore, velocity: P(0, 0, -0.1))
  func next() -> FlightWish {
    asked += 1
    return move
  }
  order.update(now: 1.01, pose: p, telemetry: t, map: map, budget: .seconds(30), ask: next)
  #expect(order.wish.phase == .hover && asked == 0)
  t.flight = .flying
  for postWish in [false, true] {
    var trial = PhoneOrder()
    var quote = ReturnBudget.noKnownWayHome
    let called = trial.update(
      now: 1.01, pose: p, telemetry: t, map: map, budget: quote, postWish: postWish
    ) {
      quote = .seconds(17)
      return move
    }
    #expect(called && trial.wish == move)
    #expect(trial.budget == (postWish ? ReturnBudget.seconds(17) : ReturnBudget.noKnownWayHome))
  }
  var fix = p
  fix.time = 1.1
  order.update(now: 1.15, pose: fix, telemetry: t, map: map, budget: .seconds(22), ask: next)
  #expect(order.wish == move && asked == 1)
  for (now, frameAt, received) in [
    (1.05, 1.05, 1.05), (1.2, 1.1, 1.2), (Double.nan, 1.2, 1.2),
    (1.51, 1.5, 1.0), (1.71, 1.2, 1.7), (1.5, 1.6, 1.5),
  ] {
    fix.time = frameAt
    t.receivedAt = received
    order.update(now: now, pose: fix, telemetry: t, map: map, budget: .seconds(0), ask: next)
  }
  #expect(order.appAt == 1.15 && order.budget == .seconds(22) && asked == 1)
  t.receivedAt = 1.2
  fix.time = 1.2
  fix.state = .lost
  order.update(now: 1.25, pose: fix, telemetry: t, map: map, budget: .noKnownWayHome, ask: next)
  #expect(order.appAt == 1.25 && order.wish.phase == .hover && asked == 1)
}

@Test func drainingTheLastFrameCannotResampleTelemetry() {
  for n in [0, 899, 7199] {
    let sampled = (2 * n...2 * n + 4).filter { FlightSample.samplesMotion(picture: n, tick: $0) }
    #expect(sampled == [2 * n + 1])
  }
}

@Test func pairedScenesChangeOnlyWithTheSelectedSeed() throws {
  for name in ["home", "ranch", "factory"] {
    let standard = try Site(name)
    let same = try Site(name, seed: 2)
    let other = try Site(name, seed: 1)
    #expect(standard.world.boxes == same.world.boxes)
    #expect(standard.world.wind == same.world.wind)
    #expect(other.world.seed == 1)
    #expect(other.world.boxes != same.world.boxes || other.world.wind != same.world.wind)
  }
}

@Test func padAuditDistinguishesMissingSparseUncertainAndExpiredReturns() throws {
  let site = try Site("home")
  let p = P(0, 1.4, 0)
  var map = Volume(space: site.world.space, launch: p)
  map.observation = 2
  var s = Support(seen: 2)
  s.add(0, sigma: 0.01)
  map.support[Key(0, 0, 0)] = s
  s.add(0, sigma: 0.06)
  map.support[Key(-1, 0, 0)] = s
  var stale = Support(seen: 1.59)
  stale.add(0, sigma: 0.02)
  stale.add(0, sigma: 0.01)
  map.support[Key(0, 0, -1)] = stale
  let r = try #require(PadAudit(map, at: p, half: 0.1, time: 2))
  #expect(r.columns == 4 && r.missing == 1 && r.sparse == 1 && r.uncertain == 1 && r.old == 1)
  #expect(r.ready == 0 && r.updated && r.result == "unknown")
  #expect(PadAudit(map, at: p, half: .nan, time: 2) == nil)
  #expect(PadAudit(map, at: P(.infinity, 0, 0), half: 1, time: 2) == nil)
}

@Test func aLatchIsNotProofAndQueueDrainCannotIssueLand() throws {
  let site = try Site("home")
  let profile = SimulatedWorld.profile
  let map = Volume(space: site.world.space, launch: site.world.launch.position)
  var core = FlightGuardCore(profile: profile)
  let t = Telemetry(receivedAt: 1, flight: .landing, motorsOn: true, landingDemanded: true)
  let pose = PoseEstimate(time: 1, state: .lost)
  let input = GuardInputs(
    prior: core, map: map, now: 1, appAt: 1, pose: pose, telemetry: t, command: .none,
    budget: .noKnownWayHome, profile: profile)
  let wish = FlightWish(phase: .hover)
  let decision = core.step(
    now: 1, wish: wish, pose: pose, telemetry: t, pictureAt: 1, space: map, appAt: 1)
  let audit = try #require(
    LandingAudit(input, after: core, decision: decision, shaftAge: 0, applied: false))
  #expect(audit.latch == "aircraft")
  #expect(audit.evidence != "proved shaft" && !audit.applied)
  #expect(input.replay(wish) == decision)
}

@Test func zeroDoorwayLocksCountAsFailureAndDoNotStopTheNextSeed() {
  var failures = 0
  var results = [Double]()
  for seed: UInt64 in [124, 125] {
    var score = DoorwayScore()
    score.observe(region: false, locked: true)
    #expect(score.percent == nil && score.failures(seed: seed) == 1)
    for _ in 0..<53 { score.observe(region: true, locked: seed == 125) }
    if let percent = score.percent { results.append(percent) }
    failures += score.failures(seed: seed)
  }
  #expect(failures == 1 && results == [0, 100])
  var short = DoorwayScore()
  short.observe(region: true, locked: true)
  #expect(short.failures(seed: 2) == 1)
}

@Test func scriptedOutlineDoesNotConfirmItselfOrRewriteThePermission() throws {
  let script = Script(instruction: "Do the west half of the parcel", direction: "W", latency: 1.428)
  let site = try Site("home", seed: 7, layout: 7)
  let draft = try script.draft(site)
  #expect(!draft.isConfirmed)
  #expect(draft.mayFly.map(\.outline) == [site.lot.outline])
  #expect(draft.scan[0].outline.allSatisfy { $0.x <= 0 })
  #expect(draft.scan[0].outline.contains { $0.x < 0 })
  var mismatch = script
  mismatch.direction = "S"
  #expect(throws: DroneFailure.self) { try mismatch.draft(site) }
  #expect(throws: DroneFailure.self) { try Site("home", seed: 7, layout: 8) }
}

@Test func directionEvidenceSeparatesSpeedFromItsProjection() throws {
  let rate = P(0.08, 0, -0.06)
  let move = FlightWish(phase: .explore, velocity: P(0, 0, -0.2))
  let (_, along, cutoff) = Veto.direction(rate, move)
  #expect(abs(along - 0.06) < 1e-12)
  let limit = try #require(cutoff)
  #expect(abs(limit - 0.1 * cos(0.1)) < 1e-12)
  let (_, speed, maximum) = Veto.direction(rate, FlightWish(phase: .turn, turn: 0.2))
  #expect(abs(speed - 0.1) < 1e-12 && maximum == 0.03)
}

@Test func rotatingHomesUseTheirActualThreshold() throws {
  for seed in 1...8 {
    let world = try Site("homes", seed: UInt64(seed)).world
    #expect(world.home == seed % 8)
    #expect((world.doorway != nil) == [1, 2, 3, 5, 6].contains(seed))
  }
}

@Test func ownerStartsInsideTheFirstRoomEvenWhenTheSpinSawBeyondIt() throws {
  for seed in [1, 2, 3, 5, 6] {
    let site = try Site("homes", seed: UInt64(seed))
    let threshold = try #require(site.world.doorway)
    #expect(site.startingRoom.outline.allSatisfy { $0.y >= threshold.z })
    #expect(site.lot.outline.contains { $0.y < threshold.z })
    #expect(site.startingRoom.isValid)
    let room = Area(site.startingRoom)
    let mission = Mission(
      scan: [room], mayFly: [room], launches: [site.world.launch.position],
      heightLimit: site.world.space.ceiling)
    let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
    var guardCore = FlightGuardCore(profile: SimulatedWorld.profile, controls: controls)
    let shown = guardCore.previewMission(mission, at: 0)
    let preview = try #require(shown)
    let accepted = guardCore.confirmByPersonPress(
      preview, current: mission, using: controls, at: 0.1)
    let confirmed = try #require(accepted)
    #expect(!confirmed.allows(threshold - P(0, 0, 0.2), halfExtents: .zero))
  }
  #expect(OwnerChoice.none.press(asked: 2, now: 100) == nil)
  #expect(OwnerChoice.yes.press(asked: 2, now: 3.99) == nil)
  #expect(OwnerChoice.yes.press(asked: 2, now: 4) == .scan)
  #expect(OwnerChoice.no.press(asked: 2, now: 4) == .notNow)
  #expect(OwnerChoice.late.press(asked: 2, now: 32) == nil)
  #expect(OwnerChoice.late.press(asked: 2, now: 32.25) == .scan)
  #expect(OwnerChoice.late.press(asked: 2, now: .nan) == nil)
}
