import Testing
@testable import DroneKit

struct Corridor: FreeSpace {
  var distance: Double = 10
  var speed = 0.5
  var halfWidth = 10.0
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { speed }
  var ceiling: Double? = 10
  var seen = 0.0
  var shaft: LandingShaft?
  var spot: SIMD3<Double>?
  func nearestLandingSpot(from p: SIMD3<Double>, halfExtents: SIMD3<Double>) -> SIMD3<Double>? {
    spot
  }
  func landingShaft(at p: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft {
    if p == spot { return .clear(surfaceHeight: -1, seenAt: seen) }
    return shaft ?? (distance > 0 ? .clear(surfaceHeight: -1, seenAt: seen) : .blocked)
  }
  func freeTravel(from: SIMD3<Double>, along: SIMD3<Double>, halfExtents: SIMD3<Double>,
    limit: Double) -> Double
  {
    guard halfExtents.x < halfWidth, halfExtents.min() >= 0.12, halfExtents.x >= 0.21 else { return 0 }
    return min(distance, limit)
  }
}

let testProfile = DroneProfile(model: "Test", simulated: true, halfExtents: SIMD3(0.1, 0.05, 0.1),
  lens: Lens(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true), gimbalRange: -1...0,
  // A fixture is in the air at once.
  fullStick: StickCalibration(right: 1, up: 1, forward: 1, turn: 1, braking: 0.6, takeOffExcursion: 1.2, takeOffSeconds: 0.1), flightSeconds: 200)

struct Fixture {
  var core: FlightGuardCore
  init(core: FlightGuardCore = testCore()) { self.core = core }
  var telemetry = Telemetry(receivedAt: 0, flight: .flying, motorsOn: true, batteryPercent: 90, height: 1, velocity: .zero, attitude: .zero)
  var pose = PoseEstimate(time: 0, state: .locked,
    body: Pose(position: .zero, rotation: SIMD4(0, 0, 0, 1)), error: 0.01, confidence: 1)
  var wish = FlightWish(phase: .explore, velocity: SIMD3(0, 0, -5))
  var space = Corridor()
  var budget: Double? = 0
  var offset = 0.0
  var showPad = true
  var view: LandingView?
  var homeRoute: FlightGuardCore.HomeRoute?

  // Relative test clock starts after the stationary lock and explicit operator launch.
  mutating func prime(launch: Bool = true) {
    let original = telemetry
    telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
      height: 0, velocity: .zero, attitude: .zero)
    if launch { pose.body?.position.y = -1 }
    _ = step(0)
    _ = step(0.25)
    if launch { #expect(step(0.3, .takeOff).action == .takeOff) }
    offset = launch ? 1 : 0.4
    pose.body?.position.y = 0
    telemetry = original
  }
  mutating func step(_ now: Double, _ command: FlightGuardCore.OperatorCommand = .none,
    picture: Double? = nil, app: Double? = nil, motion: Double? = nil, at: Double? = nil)
    -> FlightGuardCore.Decision
  {
    telemetry.receivedAt = (motion ?? now) + offset
    pose.time = (at ?? now) + offset
    space.seen = pose.time
    let p = pose.body?.position ?? .zero
    let image = PadImage(time: pose.time, position: p)
    pose.camera = image.camera
    var match = view
    if showPad, case let .clear(_, seen) = space.landingShaft(at: p, halfExtents: .zero),
      (0...0.5).contains(now + offset - seen) { match = image.match() }
    return core.step(now: now + offset, wish: wish, pose: pose, telemetry: telemetry,
      pictureAt: (picture ?? now) + offset, space: space, appAt: (app ?? now) + offset,
      command: command, returnSeconds: budget, landingView: match, homeRoute: homeRoute)
  }
}

@Test func proofCannotBePartial() {
  var profile = testProfile
  profile.simulated = false
  profile.proven = FlightGuardCore.requiredProof
  #expect(FlightGuardCore.eligible(profile))
  for key in profile.proven {
    var partial = profile
    partial.proven.remove(key)
    var f = Fixture(core: FlightGuardCore(profile: partial))
    f.telemetry.flight = .grounded
    f.telemetry.height = 0
    f.telemetry.motorsOn = false
    #expect(f.step(1, .takeOff).reason == .locked)
    f.telemetry.flight = .flying
    f.telemetry.motorsOn = true
    #expect(f.step(2).action == .land)
  }
  profile.lens.calibrated = false
  #expect(!FlightGuardCore.eligible(profile))
  profile.simulated = true
  #expect(!FlightGuardCore.eligible(profile))
}

@Test func stopWinsAndStaysLatchedUntilTelemetry() {
  var f = Fixture()
  f.prime()
  f.telemetry.batteryCritical = true
  #expect(f.step(0, .stop).reason == .stopped)
  f.telemetry.batteryCritical = false
  #expect(f.step(1).action == .land)
  #expect(f.step(2).action == .land)
  #expect(f.step(3).action == .land)
  #expect(f.step(4, motion: 2).action == .land)
  f.telemetry.flight = .grounded
  f.telemetry.motorsOn = nil
  f.telemetry.height = 0
  #expect(!f.step(5).landed)
  f.telemetry.motorsOn = false
  #expect(!f.step(6).landed)
  #expect(!f.step(6.25).landed)
  #expect(f.step(6.5).landed)
  #expect(f.step(7, .takeOff).landed)
}

@Test func staleAndHostileInputs() {
  for i in 0..<10 {
    var f = Fixture()
    f.prime()
    _ = f.step(1)
    switch i {
    case 0: f.pose.confidence = .nan
    case 1: f.pose.body?.rotation.w = 2
    case 2: f.pose.body?.position.x = 100
    case 3: f.wish.velocity.z = .infinity
    case 4: f.telemetry.batteryPercent = nil
    case 5: f.telemetry.flight = .unknown
    case 6: f.telemetry.motorsOn = nil
    default: break
    }
    for time in [1.1, 3.2] {
      let result = f.step(time, picture: i == 7 ? 0.9 : time, motion: i == 8 ? 0.9 : time,
        at: i == 9 ? 0.9 : time)
      #expect(result.sticks == .neutral)
      let cameraOnly = [0, 1, 2, 7, 9].contains(i)
      #expect(result.action == (time < 3 || cameraOnly ? .none : .land), "case \(i)")
    }
  }
}

@Test func speedClearanceAndRotation() {
  var f = Fixture()
  f.prime()
  #expect(Float(f.step(1).sticks.forward) == 0.5)
  let c = 0.5.squareRoot()
  f = Fixture()
  f.pose.body?.rotation = SIMD4(0, c, 0, c)
  f.prime()
  f.pose.confidence = 0.6
  #expect(Float(f.step(2).sticks.right) == 0.3)
  f.space.distance = 0.02
  let slowed = f.step(3).sticks.right
  #expect(slowed > 0 && slowed < 0.06)
  f.telemetry.velocity = SIMD3(1, 0, 0)
  #expect(f.step(4).reason == .blocked)
  f.space.distance = 0
  f.telemetry.batteryPercent = 15
  #expect(f.step(5).reason == .battery)
  f.space.distance = 10
  f.telemetry.batteryPercent = 40
  f.budget = 45
  #expect(f.step(6).reason == .battery)
}

@Test func silenceAndTakeOff() {
  var f = Fixture()
  f.telemetry.flight = .grounded
  f.telemetry.motorsOn = false
  f.telemetry.height = 0
  f.space.distance = 1
  #expect(f.step(0, .takeOff).reason == .blocked)
  f.space.distance = 2
  _ = f.step(0.75)
  #expect(f.step(1, .takeOff).action == .takeOff)
  #expect(f.step(2, .takeOff).action == .none)
  f.telemetry.flight = .takingOff
  f.telemetry.motorsOn = true
  #expect(f.step(3).sticks == .neutral)
  f.telemetry.flight = .flying
  #expect(f.step(4).sticks.forward > 0)
  #expect(f.step(5, app: 4).sticks == .neutral)
  #expect(f.step(7, app: 4).action == .land)
}

@Test func diagnosticsCannotAuthorizeContradictoryMotion() {
  var f = Fixture()
  f.prime()
  _ = f.step(1)
  f.telemetry.flight = .grounded
  f.telemetry.motorsOn = false
  #expect(!f.step(1.1, .stop, motion: 1).landed)
  #expect(!f.step(1.2).landed)
  f.telemetry.height = 0
  #expect(!f.step(1.3).landed)
  #expect(!f.step(1.6).landed)
  #expect(f.step(1.9).landed)
}

@Test func outdoorVectorAndStaleMotion() {
  var profile = testProfile
  var full = StickCalibration(right: 0, up: 0, forward: 0, turn: 0, braking: 0.6, takeOffExcursion: 1.2)
  full.right = 2
  full.forward = 2
  full.up = 2
  full.turn = 2
  profile.fullStick = full
  var f = Fixture(core: testCore(profile))
  f.space.speed = 1.5
  f.prime()
  f.wish.velocity = SIMD3(3, 4, 0)
  let s = f.step(0).sticks
  #expect(Float(s.right * 2) == 0.9)
  #expect(Float(s.up * 2) == 1.2)
  f.telemetry.height = nil
  #expect(f.step(1).sticks == .neutral)
}

@Test func blockedSpaceCannotStarveAnEmergencyLanding() {
  var f = Fixture()
  f.prime()
  f.space.distance = 0
  f.telemetry.batteryPercent = 10
  #expect(f.step(0).sticks == .neutral)
  #expect(f.step(2).action == .land)
}

@Test func prolongedTakeOffNeverBecomesMotionAuthorization() {
  var f = Fixture()
  f.prime(launch: false)
  f.telemetry = Telemetry(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 85, height: 0, velocity: .zero, attitude: .zero)
  #expect(f.step(0, .takeOff).action == .takeOff)
  f.telemetry.flight = .takingOff
  f.telemetry.motorsOn = true
  #expect(f.step(7).sticks == .neutral)
  #expect(f.step(8).action == .land)
  f.telemetry.flight = .flying
  #expect(f.step(9).sticks == .neutral)
}

@Test func absentMomentumCannotBeAssumedStationary() {
  var f = Fixture()
  f.prime()
  f.telemetry.velocity = nil
  #expect(f.step(1).sticks == .neutral)
  #expect(f.step(3).action == .land)
}

@Test func steadyDescentDoesNotNeedMoreLandCommands() {
  var f = Fixture()
  f.prime()
  #expect(f.step(0, .land).action == .land)
  f.telemetry.flight = .landing
  for i in 1...4 {
    f.telemetry.height = 1 - 0.2 * Double(i)
    #expect(f.step(Double(i)).action == .none)
  }
}

@Test func physicalEnvelopeIsRequired() {
  var p = testProfile
  p.fullStick?.braking = nil
  #expect(!FlightGuardCore.eligible(p))
  p.fullStick?.braking = 0.5
  p.fullStick?.takeOffExcursion = .nan
  #expect(!FlightGuardCore.eligible(p))
  p.fullStick?.takeOffExcursion = 2.5
  var f = Fixture(core: testCore(p))
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  f.space.distance = 2
  _ = f.step(0.75)
  #expect(f.step(1, .takeOff).reason == .blocked)
}

@Test func repeatedGroundCannotEndSupervision() {
  var proof = Touchdown()
  var t = Telemetry(receivedAt: 0, flight: .flying, motorsOn: true, height: 3, velocity: .zero, attitude: .zero)
  _ = proof.observe(t)
  t.flight = .grounded
  t.motorsOn = false
  t.height = 0
  for i in 1...5 {
    t.receivedAt = Double(i) / 4
    #expect(proof.observe(t) == false)
    #expect(proof.observe(t) == false)
  }
  t.receivedAt = 1.5
  #expect(proof.observe(t) == true)
  t.motorsOn = true
  t.receivedAt = 1.6
  #expect(proof.observe(t) == false)
}

@Test func launchRequiresContinuousUsableLock() {
  var f = Fixture()
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  #expect(f.step(0, .takeOff).action == .none)
  f.pose.confidence = 0.5
  #expect(!f.pose.usableLock)
  #expect(f.step(0.25, .takeOff).action == .none)
  f.pose.confidence = 1
  #expect(f.step(0.3, .takeOff).action == .none)
  #expect(f.step(0.55, .takeOff).action == .takeOff)
}

@Test func routeCostAndElapsedTimeCanOnlyShortenEndurance() {
  var f = Fixture()
  f.prime()
  #expect(!f.step(0).landing)
  f.telemetry.batteryPercent = 100
  #expect(f.step(140).reason == .battery)
  for value: Double? in [nil, .nan, -1, .infinity, 145] {
    var g = Fixture()
    g.prime()
    g.budget = value
    let d = g.step(0)
    if value == 145 { #expect(d.reason == .battery && d.action == .land) }
    else { #expect(d.reason == .noWayHome && d.sticks == .neutral && !d.landing) }
  }
}

@Test func independentCeilingLimitsLaunchAndAscent() {
  var f = Fixture()
  f.prime(launch: false)
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  for y: Double? in [nil, .nan, 1.2] {
    f.space.ceiling = y
    #expect(f.step(0, .takeOff).action == .none)
  }
  var g = Fixture()
  g.prime()
  g.space.ceiling = 0.16
  g.wish.velocity = SIMD3(0, 1, 0)
  #expect(g.step(0).sticks.up < 0.05)
  g.telemetry.height = 1.5
  #expect(g.step(0.05).sticks == .neutral)
}

@Test func relocalizationRequiresHeadingAgreementAndStableReacquisition() {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  f.pose.state = .lost
  #expect(f.step(0.1).sticks == .neutral)
  f.pose.state = .locked
  f.pose.body?.rotation = SIMD4(0, 1, 0, 0)
  #expect(f.step(0.6).sticks == .neutral)
  f.pose.body?.rotation = SIMD4(0, 0, 0, -1)
  #expect(f.step(0.7).sticks == .neutral)
  #expect(f.step(1).sticks == .neutral)
  #expect(f.step(1.21).sticks.forward > 0)
  f.telemetry.attitude?.y = 0.4
  #expect(f.step(1.25).sticks == .neutral)
}

@Test func brakeBeforeYawOrCrossTrackMotion() {
  var f = Fixture()
  f.prime()
  f.telemetry.velocity = SIMD3(0, 0, -0.4)
  f.wish.turn = 0.9
  #expect(f.step(0).sticks == .neutral)
  f.telemetry.velocity = .zero
  let rotate = f.step(0.1).sticks
  #expect(rotate.forward == 0 && rotate.turn > 0)
  f.wish.turn = 0
  f.pose.velocity = SIMD3(0.3, 0, 0)
  #expect(f.step(0.2).sticks == .neutral)
  f.pose.velocity = .zero
  #expect(f.step(0.3).sticks.forward > 0)
}

@Test func overrideRequiresAckContinuousStallAndCurrentSupport() {
  for scenario in 0...5 {
    var f = Fixture()
    f.prime()
    #expect(f.step(0, .stop).action == .land)
    if scenario != 0 { f.core.landAccepted(at: 1.01) }
    var pushed = false
    for i in 1...20 {
      if scenario == 1 { f.space.shaft = .unknown }
      if scenario == 2 { f.space.shaft = .clear(surfaceHeight: -1, seenAt: 0) }
      if scenario == 3 && i == 10 { continue }
      if scenario == 4 { f.telemetry.velocity = SIMD3(0, -0.1, 0) }
      if scenario == 3 && i == 11 { continue }
      let d = f.step(Double(i) / 4)
      if d.action == .forceLand { pushed = true }
      #expect(d.sticks == .neutral)
    }
    #expect(pushed == (scenario == 5))
  }
}

@Test func discretionaryLandingDivertsButStopNeverMoves() {
  var f = Fixture()
  f.prime()
  f.space.shaft = .blocked
  f.space.spot = SIMD3(0.5, 0, 0)
  let move = f.step(0, .land)
  #expect(move.sticks.right > 0 && move.action == .none)
  var stopped = f
  let d = stopped.step(0.1, .stop)
  #expect(d.sticks == .neutral && d.action == .none && d.needsHelp)
  #expect(stopped.step(1).sticks == .neutral)
  stopped.pose.state = .lost
  #expect(stopped.step(1.25).action == .none)
  #expect(stopped.step(3.25).action == .none)
  var jump = f
  jump.pose.body?.position.x = 0.5
  #expect(jump.step(1).action == .none)
  // Integrate 0.5 m of measured travel to the verified spot, ending stationary.
  f.telemetry.velocity = [0.5, 0, 0]
  f.pose.body?.position.x = 0.125
  #expect(f.step(0.5).action == .none)
  f.pose.body?.position.x = 0.375
  #expect(f.step(1).action == .none)
  f.telemetry.velocity = .zero
  f.pose.body?.position.x = 0.5
  #expect(f.step(1.5).action == .land)
  f.space.spot = nil
  let intruder = f.step(2.5)
  #expect(intruder.needsHelp && intruder.action == .none)
}

@Test func unknownOrInaccessibleSupportRequestsHelp() {
  var f = Fixture()
  f.prime()
  f.wish.phase = .land
  f.space.shaft = .unknown
  #expect(f.step(0).needsHelp)
  f.space.spot = SIMD3(1, 0, 0)
  f.space.distance = 0.4
  #expect(f.step(0.1).sticks == .neutral)
  f.telemetry.batteryCritical = true
  #expect(f.step(0.2).action == .land)
}

@Test func confirmationRequiresCurrentRequestOrHumanClearance() {
  var f = Fixture()
  f.prime()
  #expect(f.step(0, .stop).action == .land)
  f.core.landAccepted(at: 1.01)
  f.telemetry.flight = .landing
  f.telemetry.confirmationRequestedAt = 2
  var blocked = f
  #expect(f.step(1).action == .confirmLanding)
  blocked.space.shaft = .blocked
  // A question that answers our own LAND gets no second LAND over somebody.
  let asked = blocked.step(1)
  #expect(asked.action == .none && asked.helpReason == .somethingBelow)
  #expect(blocked.step(1.1, .landHere).action == .confirmLanding)
  #expect(blocked.step(2.2, .landHere).action == .land)
  #expect(blocked.step(3.3).action != .forceLand)
}

@Test func airborneAttachmentCannotBeClearedByOneGroundSample() {
  var f = Fixture()
  f.telemetry.flight = .takingOff
  #expect(f.step(0).action == .land)
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, height: 0, velocity: .zero)
  #expect(!f.step(0.05).landed)
  f.telemetry.flight = .flying
  f.telemetry.motorsOn = true
  #expect(f.step(1.1).action == .land)
}

@Test func unacknowledgedLandKeepsAskingForHelpEvenWithClearSupport() {
  var f = Fixture()
  f.prime()
  #expect(f.step(0, .stop).action == .land)
  for i in 1...24 {
    let result = f.step(Double(i) / 4)
    #expect(result.action != .forceLand)
    if i >= 12 { #expect(result.needsHelp) }
  }
}

@Test func reconnectRequiresNewAcceptanceBeforeConfirmation() {
  var f = Fixture()
  f.prime()
  _ = f.step(0, .stop)
  f.core.landAccepted(at: 1.01)
  _ = f.step(1, motion: 0)
  f.telemetry.flight = .landing
  f.telemetry.confirmationRequestedAt = 3
  #expect(f.step(2).action == .land)
  f.core.landAccepted(at: 3.01)
  f.telemetry.confirmationRequestedAt = 4
  #expect(f.step(3).action == .confirmLanding)
}

@Test func reorderedTouchdownDoesNotRefreshOrEraseGroundEvidence() {
  var proof = Touchdown()
  var t = Telemetry(receivedAt: 1, flight: .grounded, motorsOn: false, height: 0, velocity: .zero)
  func observe(_ time: Double) -> Bool {
    t.sourceOrder = (t.sourceOrder ?? 0) + 1
    t.receivedAt = time
    return proof.observe(t)
  }
  #expect(!observe(1))
  #expect(!observe(1.3))
  #expect(!observe(1.2))
  #expect(observe(1.5))
  #expect(observe(1.45))
  t.motorsOn = true
  #expect(!observe(1.4))
  t.motorsOn = false
  #expect(!observe(1.6))
  #expect(!observe(1.7))
  #expect(!observe(2.25))
  #expect(!observe(2.5))
  #expect(observe(2.75))
}

/// Written out on purpose: a join of two branches once dropped four of these
/// without a sign. Each one alone keeps a real aircraft on the ground.
@Test func everyBenchProofIsRequired() {
  let keys: Set<String> = [
    "open-air", "gps", "slope", "wires", "sections", "link", "land", "link-loss", "lens", "sticks",
    "ring", "files", "track", "room", "hold-time", "land-start", "land-speed", "land-stop", "place",
    "draught", "airflow", "outline", "transition", "spin-match",
  ]
  #expect(FlightGuardCore.requiredProof == keys)
  var profile = testProfile
  profile.simulated = false
  profile.proven = keys
  #expect(FlightGuardCore.eligible(profile))
  for key in keys {
    profile.proven = keys.subtracting([key])
    #expect(!FlightGuardCore.eligible(profile), "\(key)")
  }
}
