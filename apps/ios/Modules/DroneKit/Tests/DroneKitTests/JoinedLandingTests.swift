import Foundation
import Testing
@testable import DroneKit

// The reviewer’s floor projection with the simulator’s normalized intrinsics.
// Only actual views at the commanded pitch refresh a floor cell.
private final class ProjectedFloor: FreeSpace, @unchecked Sendable {
  var seen = [Double](repeating: -9, count: 41*41)
  var pitch = 0.0
  var ceiling: Double? { 4 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    p.y + u.y*limit - h.y > -1 && p.y + u.y*limit + h.y < 4 ? limit : 0
  }
  func look(height: Double, time: Double) {
    for i in 0..<41 {
      for j in 0..<41 {
        let x = Double(i-20)*0.05, forward = Double(j-20)*0.05
        let depth = forward*cos(pitch) - height*sin(pitch)
        let up = -forward*sin(pitch) - height*cos(pitch)
        if depth > 0.1 && abs(x/depth)*0.55 < 0.5 && abs(up/depth)*0.55*16/9 < 0.5 {
          seen[i*41+j] = time
        }
      }
    }
  }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft {
    var oldest = Double.infinity
    for i in 0..<41 where abs(Double(i-20)*0.05 - p.x) <= h.x {
      for j in 0..<41 where abs(Double(j-20)*0.05 + p.z) <= h.z {
        oldest = min(oldest, seen[i*41+j])
      }
    }
    return oldest < 0 ? .unknown : .clear(surfaceHeight: -1, seenAt: oldest)
  }
}

@Test func joinedLookRefreshesMapThroughSimulatorLens() {
  for height in [1.3, 1.45, 1.9] {
    for spoiled in [0.0, 2.0] {
      var profile = testProfile
      profile.gimbalRange = -1.48...1.05
      profile.halfExtents = [0.14,0.06,0.14]
      profile.wind = 0.45
      profile.lens.fx = 0.55
      profile.lens.fy = 0.55 * 16 / 9
      let controls = testControls
      var core = FlightGuardCore(profile: profile, controls: controls)
      let draft = testDraft()
      let shown = core.previewMission(draft, at: 0)!
      #expect(core.confirmByPersonPress(shown, current: draft, using: controls, at: 0) != nil)
      var f = Fixture(core: core)
      f.prime()
      _ = f.step(0)
      let floor = ProjectedFloor()
      floor.pitch = -50 * .pi / 180
      f.pose.velocityError = 0.01
      f.pose.body?.position.y = height - 1
      f.telemetry.height = height
      var command = floor.pitch
      var landed = false, now = height   // the climb comes before the look
      for tick in 0..<400 {
        let t = Double(tick)/20
        f.pose.body?.position.y = now - 1
        f.telemetry.height = now
        floor.pitch += max(-0.075, min(0.075, command - floor.pitch))
        if t > spoiled { floor.look(height: now, time: 2 + t) }
        f.pose.time = 2 + t
        f.telemetry.receivedAt = f.pose.time
        f.telemetry.gimbalPitch = floor.pitch
        let d = f.core.step(now: 2 + t, wish: .init(phase: .land, gimbalPitch: -1.48),
          pose: f.pose, telemetry: f.telemetry, pictureAt: 2 + t, space: floor,
          appAt: 2 + t, returnSeconds: 0)
        if let pitch = d.gimbalPitch { command = pitch }
        now += d.sticks.up * (profile.fullStick?.up ?? 0) / 20
        if d.action == .land {
          landed = d.mapOnly && d.helpReason == nil
          break
        }
      }
      #expect(landed, "height \(height), spoiled \(spoiled)")
    }
  }
}

@Test func joinedLostZeroAndFlickerCannotOutwaitDeadline() {
  for flicker in [false, true] {
    var f = Fixture()
    f.prime()
    f.space.halfWidth = 0.8
    f.wish.phase = .hover
    _ = f.step(0)
    var forced = false
    for i in 1...150 {
      f.pose.state = flicker && i % 20 < 3 && i > 10 ? .locked : .lost
      let d = f.step(Double(i)/20)
      if d.action == .land {
        forced = d.helpReason == .landingSiteUnverified && d.driftEmergency
        break
      }
    }
    #expect(forced)
  }
}

@Test func joinedLostHeightOpposesVerticalDrift() {
  var f = Fixture()
  f.prime()
  f.wish.phase = .hover
  _ = f.step(0)
  f.pose.state = .lost
  f.telemetry.height = 1.4
  let d = f.step(0.5)
  #expect(Float(d.sticks.up) < 0 && d.sticks.right == 0 && d.sticks.forward == 0)
}

@Test func joinedFreshPositionRejectsFalseSwayEmergency() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 0.8
  f.wish.phase = .hover
  f.budget = nil
  for i in 0...400 {
    let t = Double(i)/20
    let v = 0.06 * sin(0.6*t)
    f.telemetry.velocity = [(v*10).rounded()/10,0,0]
    f.pose.velocity = [v,0,0]
    f.pose.body?.position.x = 0.1 * (1 - cos(0.6*t))
    let d = f.step(t)
    if d.action == .land { Issue.record("Sway forced LAND at \(t)"); break }
  }
}

@Test func joinedHighLookHappensOnce() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  _ = f.step(-0.1)
  f.pose.body?.position.y = 0.9
  f.telemetry.height = 1.9
  f.wish.phase = .land
  var looks = 0, previous = false
  for tick in 0...400 {
    let steep = f.step(0.5 + Double(tick)/20).gimbalPitch == -1
    if steep && !previous { looks += 1 }
    previous = steep
  }
  #expect(looks == 1)
}

@Test func joinedTypicalProjectionFitsOnlyAtHeight() {
  for height in [1.45, 1.9] {
    var profile = testProfile
    profile.lens.fx = 0.55
    profile.lens.fy = 0.55 * 16 / 9
    profile.gimbalRange = -1.48...1.05
    profile.halfExtents = [0.14,0.06,0.14]
    profile.wind = 0.45
    var f = Fixture(core: testCore(profile))
    f.prime()
    _ = f.step(0)
    f.pose.error = 0.01
    f.pose.velocityError = 0.02
    f.pose.body?.position.y = height - 1
    f.telemetry.height = height
    f.showPad = false
    f.wish.phase = .land
    var pitch = 0.0, at = 0.5
    while pitch > -1.48 && at < 60 {   // two climbs that fail, then slowly down
      at += 0.05
      pitch = f.step(at).gimbalPitch ?? pitch
    }
    #expect(pitch == -1.48)
    at += 1.05
    var image = PadImage(time: at, position: [0,height-1,0])
    image.camera.rotation = [sin(pitch/2),0,0,cos(pitch/2)]
    image.frame.lens = profile.lens
    image.width = 0.70
    image.air = 3
    f.pose.camera = image.camera
    f.pose.time = at
    f.telemetry.gimbalPitch = pitch
    f.telemetry.receivedAt = at + 0.1
    let d = f.core.step(now: at + 0.1, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: at, space: f.space, appAt: at + 0.1, returnSeconds: 1, landingView: image.match())
    #expect((d.action == .land && !d.needsHelp) == (height == 1.9))
  }
}

@Test func joinedCreditExcludesHelpAndMapOnly() {
  for mode: FlightGuardCore.PadPicture in [.required, .notConnected] {
    for blocked in [false, true] {
      var f = Fixture(core: testCore(padPicture: mode))
      f.prime()
      if blocked { f.space.shaft = .blocked }
      f.telemetry.batteryPercent = 20
      let d = f.step(0)
      #expect(d.action == .land)
      #expect(d.verifiedLanding == (mode == .required && !blocked))
      #expect(d.needsHelp == blocked)
    }
  }
}

@Test func joinedLostSignedIntegralAndFixedExpiry() {
  for scenario in 0...6 {
    var f = Fixture()
    f.prime()
    f.space.halfWidth = 0.8
    f.wish.phase = .hover
    _ = f.step(0)
    f.pose.state = .lost
    var first = -1.0
    for i in 1...140 {
      let t = Double(i)/20
      let sign = (i / 10).isMultiple(of: 2) ? 1.0 : -1
      switch scenario {
      case 0: f.telemetry.velocity = [i % 20 < 18 ? 0.2 : 0, 0, 0]
      case 1: f.telemetry.velocity = [0.1, 0, sign * 0.2]
      case 2: f.telemetry.velocity = [0.1 * sign,0,0]
      case 3: f.telemetry.velocity = [0.09,0,0]
      case 4: f.telemetry.velocity = [-0.1,0,0]
      case 5:
        if i % 20 < 6 { continue }
        f.telemetry.velocity = [0.2,0,0]
      default: break
      }
      let d = f.step(t)
      if d.action == .land {
        first = t
        #expect(d.driftEmergency && d.needsHelp)
        break
      }
    }
    if [0,1,4].contains(scenario) { #expect((2...2.2).contains(first)) }
    else { #expect((5...5.9).contains(first)) }
  }
}

@Test func joinedLossDeadlineSurvivesStopButProvedRecoveryClearsIt() {
  var f = Fixture()
  f.prime()
  f.showPad = false
  f.space.halfWidth = 0.8
  f.wish.phase = .hover
  _ = f.step(0)
  f.pose.state = .lost
  _ = f.step(1)
  var stopped = f
  stopped.telemetry.height = 1.4
  #expect(stopped.step(2, .stop).sticks == .neutral)
  #expect(stopped.step(6).action == .land)
  f.pose.state = .locked
  _ = f.step(3)
  _ = f.step(3.25)
  #expect(!f.step(3.5).landing)
  f.pose.state = .lost
  #expect(f.step(6).action == .none)
  #expect(f.step(10).action == .land)
}

/// Our own braking after a cruise is not a draught. Real drift that
/// continues past the priced stop still forces LAND before the deadline.
@Test func joinedBrakingAfterLossIsNotDrift() {
  for drift in [0.0, 0.2] {
    var f = Fixture()
    f.prime()
    f.wish.velocity = [0, 0, -0.5]
    f.telemetry.velocity = [0, 0, -0.5]
    f.pose.velocity = [0, 0, -0.5]
    #expect(f.step(0).sticks.forward > 0.4)
    _ = f.step(0.05)
    f.pose.state = .lost
    var first: Double?
    for tick in 1...70 where first == nil {
      let t = Double(tick) / 20
      f.telemetry.velocity = [0, 0, -max(drift, min(0.5, 0.5 - 0.6 * (t - 0.35)))]
      if f.step(0.05 + t).action == .land { first = t }
    }
    #expect((first != nil) == (drift > 0), "drift \(drift)")
    if let first { #expect((3.1...3.4).contains(first)) }
  }
}

/// Honest pressure error can exceed the movement limit for a minute. The
/// position is still proved, so one lost frame must not end the flight.
@Test func joinedHeightVetoAloneCannotRunTheLossDeadline() {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  f.telemetry.height = 1.14
  f.pose.state = .lost
  _ = f.step(0.05)
  f.pose.state = .locked
  for tick in 2...800 {
    f.pose.state = tick == 700 ? .lost : .locked
    let d = f.step(Double(tick) / 20)
    #expect(d.action == .none && d.sticks == .neutral)
    if (13..<700).contains(tick) { #expect(!d.landing) }
    if d.action != .none { break }
  }
}

private actor PadDrone: Drone {
  nonisolated let profile: DroneProfile
  private(set) var target = 0.0
  private(set) var landed = false
  init() {
    var p = testProfile
    p.lens.fx = 0.55
    p.lens.fy = 0.55 * 16 / 9
    p.gimbalRange = -1.48...1.05
    p.halfExtents = [0.14,0.06,0.14]
    p.wind = 0.45
    profile = p
  }
  func connect() -> AsyncStream<DroneEvent> { AsyncStream { $0.finish() } }
  func disconnect() {}
  func takeOff() {}
  func land() { landed = true }
  func forceLand() { Issue.record("Unexpected override") }
  func setSticks(_ sticks: Sticks) {}
  func setGimbal(pitch: Double) { target = pitch }
  func setRecording(_ on: Bool) {}
}

@Test func appDefaultGuardReachesFloorWithActualGimbalCommands() async throws {
  // Exercise Mission.swift's exact factory call, including the default
  // connection and independent actor watchdog. The plant is simulated.
  for height in [1.3, 1.45, 1.9] {
    let aircraft = PadDrone()
    let controls = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)
    let pilot = FlightGuard(drone: aircraft, controls: controls)
    let draft = testDraft()
    let shown = try #require(await pilot.previewMission(draft))
    try #require(await pilot.confirmByPersonPress(shown, current: draft, using: controls) != nil)
    func now() -> Double { ProcessInfo.processInfo.systemUptime }
    func frame(_ stamp: Double, _ h: Double, _ pitch: Double, _ phase: FlightWish.Phase) async {
      let floor = ProjectedFloor()
      floor.pitch = pitch
      floor.look(height: h, time: stamp)
      let pose = PoseEstimate(time: stamp, state: .locked,
        body: Pose(position: [0,h-1,0], rotation: [0,0,0,1]), error: 0.01, confidence: 1,
        velocityError: 0.01)
      await pilot.observe(.init(receivedAt: stamp, flight: h == 0 ? .grounded : .flying,
        motorsOn: h > 0, batteryPercent: 90, height: h, velocity: .zero, attitude: .zero))
      await pilot.update(wish: .init(phase: phase, gimbalPitch: -1.48), pose: pose,
        pictureAt: stamp, space: floor, returnSeconds: 1)
    }
    await frame(now() - 0.25, 0, 0, .hover)
    await frame(now(), 0, 0, .hover)
    try await pilot.takeOff()
    let start = now()
    var pitch = 0.0
    var last = start
    while now() - start < 7 {
      try await Task.sleep(for: .milliseconds(25))
      let time = now()
      let target = await aircraft.target
      let rate = 1.5 * (time - last)
      pitch += min(rate, max(-rate, target - pitch))
      last = time
      let h = min(height, (time - start) * 1.4)
      await frame(time, h, pitch, h < height ? .goHome : .land)
      if await aircraft.landed { break }
    }
    let decision = await pilot.decision
    #expect(await aircraft.landed)
    #expect(decision?.mapOnly == true && decision?.helpReason == nil)
    // Finish the actor's independent watchdog with ground telemetry.
    let end = now()
    while now() - end < 2 {
      await frame(now(), 0, 0, .hover)
      try await Task.sleep(for: .milliseconds(60))
      if await pilot.decision?.landed == true { break }
    }
    #expect(await pilot.decision?.landed == true)
  }
}

/// The proof kept under a height veto pays the height disagreement on
/// every side. Without the veto the same air lasts longer.
@Test func joinedHoldUnderHeightVetoPaysTheDisagreement() {
  for high in [0.0, 0.14] {
    var f = Fixture()
    f.prime()
    f.space.halfWidth = 0.97
    f.telemetry.height = 1 + high
    f.wish.phase = .hover
    _ = f.step(0)
    f.pose.state = .lost
    #expect(!f.step(0.5).landing)
    #expect(f.step(1).landing == (high > 0), "height \(high)")
  }
}

/// A square room around the pad. Everything outside is solid.
private struct Walls: FreeSpace {
  let half: Double
  var ceiling: Double? { 4 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    let q = p + u * limit
    return max(abs(p.x), abs(q.x)) + h.x < half && max(abs(p.z), abs(q.z)) + h.z < half ? limit : 0
  }
}

/// Neutral hover in a constant draught. Losses alternate with good fixes.
/// Returns seconds from the first loss to LAND, and whether the hull
/// touches a wall before the end of the descent.
private func flicker(drift: Double, half: Double, minutes: Double = 10, seed: UInt64 = 1,
  lost: ClosedRange<Double>, seen: ClosedRange<Double>) -> (land: Double?, contact: Bool) {
  var profile = testProfile
  profile.flightSeconds = 2400
  var f = Fixture(core: testCore(profile))
  f.prime()
  f.pose.velocityError = 0.01
  let room = Walls(half: half)
  var random = seed
  func draw(_ r: ClosedRange<Double>) -> Double {
    random = random &* 6364136223846793005 &+ 1442695040888963407
    return r.lowerBound + (r.upperBound - r.lowerBound) * Double(random >> 40) / Double(1 << 24)
  }
  var until = 2.0, blind = false
  for tick in 0..<Int(minutes * 1200) {
    let t = Double(tick) / 20
    if t >= until {
      blind.toggle()
      until = t + draw(blind ? lost : seen)
    }
    let x = max(0, t - 2) * drift
    if x + 0.1 >= half { return (nil, true) }
    f.telemetry.receivedAt = 1 + t
    f.telemetry.velocity = [(drift * 10).rounded() / 10, 0, 0]
    f.pose.time = 1 + t
    f.pose.state = blind ? .lost : .locked
    f.pose.body?.position = [x, 0, 0]
    f.pose.velocity = [drift, 0, 0]
    let d = f.core.step(now: 1 + t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry,
      pictureAt: 1 + t, space: room, appAt: 1 + t, returnSeconds: 0)
    if d.action == .land { return (t - 2, x + drift * (1 / 0.35 + 0.25) + 0.1 >= half) }
  }
  return (nil, false)
}

@Test func joinedShortFlickerOverProvedPlacesKeepsFlying() {
  for half in [1.0, 2.5] {
    for seen in [0.3...0.6, 0.5...5.0] {
      let o = flicker(drift: 0, half: half, minutes: 3, lost: 0.05...0.3, seen: seen)
      #expect(o.land == nil && !o.contact, "\(half) \(seen)")
    }
  }
}

@Test func joinedFlickerCannotHideDrift() {
  for half in [1.0, 2.5] {
    for drift in [0.02, 0.07, 0.12] {
      for seen in [0.3...0.6, 0.5...5.0] {
        let o = flicker(drift: drift, half: half, lost: 0.05...0.5, seen: seen)
        #expect(o.land != nil && !o.contact, "\(half) \(drift) \(seen)")
      }
    }
  }
}

@Test func joinedSingleGoodPicturesNeverResetTheClock() {
  let o = flicker(drift: 0, half: 1, minutes: 1, lost: 0.4...0.4, seen: 0.1...0.1)
  #expect((5...7).contains(o.land ?? 0))
}

@Test func joinedStableStretchPaysBackOnlyItsOwnSeconds() {
  // Each loss overruns the proved hold by about 2.3 s, each fix proves 1 s.
  let o = flicker(drift: 0, half: 1, minutes: 1, lost: 3.5...3.5, seen: 1...1)
  #expect((10...17).contains(o.land ?? 0))
  let slow = flicker(drift: 0, half: 1, minutes: 3, lost: 3.5...3.5, seen: 4...4)
  #expect(slow.land == nil)
}

/// The simulated hold time is no permission for a real aircraft.
@Test func hardwareStaysLockedUntilTheHoldTimeIsMeasured() {
  var profile = testProfile
  profile.simulated = false
  for key in ["hold-time", "land-start", "land-speed", "land-stop", "place"] {
    profile.proven = FlightGuardCore.requiredProof.subtracting([key])
    #expect(!FlightGuardCore.eligible(profile), "\(key)")
    profile.proven.insert(key)
    #expect(FlightGuardCore.eligible(profile), "\(key)")
  }
}

/// Slow sway with rounded, biased readings trips the position witness while
/// the camera is right. No motion, but no LAND in seconds either. A frozen
/// camera with the same readings must still be down before the wall.
@Test func joinedDoubtedPlaceHoldsButPaysTheMiss() {
  for frozen in [false, true] {
    var profile = testProfile
    profile.flightSeconds = 2400
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.pose.velocityError = 0.02
    f.budget = 0
    let room = Walls(half: 2.5)
    var land: Double?, held = 0, x = 0.0
    for tick in 0..<1200 where land == nil {
      let t = Double(tick) / 20
      let v = frozen ? 0.07 : 0.06 * sin(0.6 * t)
      x = frozen ? 0.07 * t : 0.1 * (1 - cos(0.6 * t))
      f.telemetry.receivedAt = 1 + t
      f.telemetry.velocity = [((v + 0.025) * 10).rounded() / 10, 0, 0]
      f.pose.time = 1 + t
      f.pose.body?.position = [frozen ? 0 : x, 0, 0]
      f.pose.velocity = [frozen ? 0 : v, 0, 0]
      let d = f.core.step(now: 1 + t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry,
        pictureAt: 1 + t, space: room, appAt: 1 + t, returnSeconds: 0)
      if d.reason == .stale { held += 1; #expect(d.sticks == .neutral) }
      if d.action == .land { land = t }
    }
    #expect(held > 20)
    if frozen { #expect(land != nil && x + 0.07 * 3.2 + 0.1 < 2.5) }
    else { #expect((land ?? 99) > 20) }
  }
}

/// New times on the same pixels are no new picture, whatever the tracker says.
/// An exposure time that stands still goes stale by itself.
@Test func joinedRepeatedPictureCountsAsNoPicture() {
  for kind in ["live", "same pixels", "same time"] {
    var f = Fixture()
    f.prime()
    let room = Walls(half: 1)
    var held: Double?, land: Double?
    for tick in 0..<400 where land == nil {
      let t = Double(tick) / 20
      let stuck = t > 1 && kind != "live"
      f.telemetry.receivedAt = 1 + t
      f.pose.time = 1 + (stuck && kind == "same time" ? 1 : t)
      let d = f.core.step(now: 1 + t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry,
        pictureAt: f.pose.time, space: room, appAt: 1 + t, returnSeconds: 0,
        pictureMark: stuck && kind == "same pixels" ? 20 : UInt64(tick))
      if d.reason == .stale { held = held ?? t }
      if d.action == .land { land = t }
    }
    if kind == "live" { #expect(held == nil && land == nil) }
    else {
      #expect((held ?? 99) <= (kind == "same time" ? 1.6 : 1.15), "\(kind) \(held ?? 99)")
      #expect((5...9).contains(land ?? 99), "\(kind) \(land ?? 99)")
    }
  }
  var frame = CameraFrame(time: 1, width: 4, height: 4, luma: .init(repeating: 90, count: 16), lens: testProfile.lens)
  let old = frame.mark
  frame.time = 2
  #expect(frame.mark == old)
  frame.luma[7] += 1
  #expect(frame.mark != old)
}

/// A draught that the controller reports too. The hover returns to its place,
/// but only through proved air. Without the lean this reached the wall.
@Test func joinedHoverLeansBackOnlyThroughProvedAir() {
  struct Behind: FreeSpace {
    var ceiling: Double? { 4 }
    func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
      limit: Double) -> Double { u.x < -0.5 ? 0 : limit }
  }
  for drift in [0.06, 0.07, 0.08, 0.12] {
    for (open, half) in [(true, 2.5), (true, 1.0), (false, 1.0)] {
      var profile = testProfile
      profile.flightSeconds = 2400
      var f = Fixture(core: testCore(profile))
      f.prime()
      f.pose.velocityError = 0.01
      var x = 0.0, v = 0.0, far = 0.0, lands = false, leans = 0, fastest = 0.0
      for tick in 0..<3600 where !lands {
        let t = Double(tick) / 20
        f.telemetry.receivedAt = 1 + t
        f.telemetry.velocity = [(v * 10).rounded() / 10, 0, 0]
        f.pose.time = 1 + t
        f.pose.body?.position = [x, 0, 0]
        f.pose.velocity = [v, 0, 0]
        let space: any FreeSpace = open ? Walls(half: half) : Behind()
        let d = f.core.step(now: 1 + t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry,
          pictureAt: 1 + t, space: space, appAt: 1 + t, returnSeconds: 0)
        if d.sticks.right != 0 { leans += 1 }
        #expect(d.sticks.forward == 0 && d.sticks.right <= 0)
        fastest = max(fastest, abs(d.sticks.right))
        lands = d.action == .land
        v = drift + d.sticks.right
        x += v / 20
        far = max(far, abs(x))
        if !open && far > 0.5 { break }
      }
      // Standing still against the draught proves nothing to the controller, so
      // that steering is charged, and the charge ends in LAND before the wall.
      if half > 2 { #expect(far + drift * 3.2 + 0.1 < half && leans > 20 && fastest <= 0.2, "\(drift) \(far)") }
      else if open {
        // At 8 cm/s the slowest way down alone takes 48 of these 100 cm, the
        // margins 42 and the charged steering the rest within a second or two.
        #expect(far < 0.55 && leans > (drift > 0.07 ? 0 : 20) && fastest <= 0.2, "\(drift) \(far) \(leans)")
        withKnownIssue("A lasting draught was held within 20 cm before steering had to be confirmed") {
          #expect(!lands && far < 0.2)
        }
      }
      else { #expect(leans == 0, "\(drift)") }
    }
  }
}

/// Too low for the pad to fit the picture: up through proved air, look, land.
@Test func joinedLowPadLookClimbsOnceInsideProvedAir() {
  struct Hall: FreeSpace {
    let top: Double
    var ceiling: Double? { top }
    func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
      limit: Double) -> Double { p.y + max(0, u.y * limit) + h.y < top ? limit : 0 }
  }
  for height in [1.3, 1.45, 1.6, 1.9] {
    for top in [4.0, 1.0] {
      var profile = testProfile
      profile.lens.fx = 0.55
      profile.lens.fy = 0.55 * 16 / 9
      profile.gimbalRange = -1.48...1.05
      profile.halfExtents = [0.14, 0.06, 0.14]
      profile.wind = 0.45
      var f = Fixture(core: testCore(profile))
      f.prime()
      _ = f.step(0)
      f.pose.velocityError = 0.01
      var said = "", y = height - 1, v = 0.0, pitch = -0.87, target = -0.87, land: Double?, highest = 0.0
      for tick in 0..<800 where land == nil {
        let t = 2 + Double(tick) / 20
        pitch += max(-0.075, min(0.075, target - pitch))
        var image = PadImage(time: t, position: [0, y, 0])
        image.camera.rotation = [sin(pitch / 2), 0, 0, cos(pitch / 2)]
        image.frame.lens = profile.lens
        image.width = 0.56
        image.air = 3
        f.pose.camera = image.camera
        f.pose.time = t
        f.pose.body?.position.y = y
        f.pose.velocity = [0, v, 0]
        f.telemetry.receivedAt = t
        f.telemetry.height = 1 + y
        f.telemetry.velocity = [0, v, 0]
        f.telemetry.gimbalPitch = pitch
        let d = f.core.step(now: t, wish: .init(phase: .land, gimbalPitch: -1.48), pose: f.pose,
          telemetry: f.telemetry, pictureAt: t, space: Hall(top: top), appAt: t, returnSeconds: 1,
          landingView: image.match())
        said = "\(d.reason) \(String(describing: d.helpReason)) \(d.sticks.up) pitch \(pitch) match \(image.match() != nil)"
        target = d.gimbalPitch ?? target
        #expect(d.sticks.up >= 0 && abs(d.sticks.right) <= 0.12 && d.sticks.forward == 0)
        if d.action == .land { land = t - 2; #expect(!d.needsHelp) }
        v = d.sticks.up
        y += v / 20
        highest = max(highest, 1 + y)
      }
      if top > 2 { #expect((land ?? 99) < 25 && highest <= 2.2, "height \(height) land \(land ?? 99) highest \(highest) last \(said)") }
      else if height < 1.45 { #expect(highest < 1.9, "\(height) \(highest)") }
    }
  }
}

/// Wider bodies need more height. Just below 2.2 m the climb still happens and
/// stops there. Above that it never starts.
@Test func joinedPadClimbEndsNearItsCeiling() {
  var tops = [Double]()
  for step in 0...40 {
    var profile = testProfile
    profile.lens.fx = 0.55
    profile.lens.fy = 0.55 * 16 / 9
    profile.gimbalRange = -1.48...1.05
    let half = 0.3 + Double(step) * 0.01
    profile.halfExtents = [half, 0.06, half]
    var f = Fixture(core: testCore(profile, padPicture: .notConnected))
    f.prime()
    _ = f.step(0)
    f.pose.velocityError = 0.01
    var y = 0.6, v = 0.0, highest = 0.0
    for tick in 0..<600 {
      let t = 2 + Double(tick) / 20
      f.pose.time = t
      f.pose.body?.position.y = y
      f.pose.velocity = [0, v, 0]
      f.telemetry.receivedAt = t
      f.telemetry.height = 1 + y
      f.telemetry.velocity = [0, v, 0]
      let d = f.core.step(now: t, wish: .init(phase: .land, gimbalPitch: -1.48), pose: f.pose,
        telemetry: f.telemetry, pictureAt: t, space: Walls(half: 5), appAt: t, returnSeconds: 1)
      if d.action == .land { break }
      v = d.sticks.up
      y += v / 20
      highest = max(highest, 1 + y)
    }
    tops.append(highest)
    #expect(highest <= 2.2, "\(half) \(highest)")
  }
  print("Pad climb tops", tops.map { ($0 * 100).rounded() / 100 })
  #expect(tops.contains { $0 > 2.1 } && tops.last! < 1.65, "\(tops)")
}

/// Under 5 cm/s the controller reads zero. A draught with an honest camera
/// and a sliding camera over a still aircraft then look the same, and once the
/// guard steers the slide hides completely. Neither may reach a wall: the net
/// steering is charged, asks for help, and ends after half a metre.
@Test func joinedBlindSteeringIsBoundedForDraughtAndSlide() {
  for slides in [false, true] {
    for speed in [0.02, 0.03, 0.045] {
      for half in [1.5, 2.5] {
        var profile = testProfile
        profile.flightSeconds = 2400
        var f = Fixture(core: testCore(profile))
        f.prime()
        f.pose.velocityError = 0.01
        var real = 0.0, seen = 0.0, v = 0.0, effort = 0.0, land: Double?, asked: Double?
        for tick in 0..<6000 where land == nil {
          let t = Double(tick) / 20
          f.telemetry.receivedAt = 1 + t
          f.telemetry.velocity = [(v * 10).rounded() / 10, 0, 0]
          f.pose.time = 1 + t
          f.pose.body?.position = [seen, 0, 0]
          f.pose.velocity = [slides ? v + speed : v, 0, 0]
          let d = f.core.step(now: 1 + t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry,
            pictureAt: 1 + t, space: Walls(half: half), appAt: 1 + t, returnSeconds: 0)
          effort += d.sticks.right / 20
          if d.needsHelp { asked = asked ?? t }
          if d.action == .land { land = t }
          v = (slides ? 0 : speed) + d.sticks.right
          real += v / 20
          seen += (slides ? v + speed : v) / 20
          #expect(abs(real) + 0.1 < half)
        }
        let end = abs(real) + speed * (1 / 0.35 + 0.25) + 0.1
        #expect(land != nil && end < half && abs(effort) <= 0.52, "\(slides) \(speed) \(half)")
        #expect((asked ?? 99) < (land ?? 0))
        print("Blind steering", slides ? "slide" : "draught", speed, "wall", half, "asks",
          asked ?? -1, "LAND", land ?? -1, "really moved", real, "effort", effort)
      }
    }
  }
}

/// The draught grows slowly, so steering hides it from the controller until
/// the blind budget ends. Low room, and with the way back closed: LAND after
/// half a metre instead of drifting on to the wall as the base did.
@Test func joinedLostHoverPlaceEndsBeforeTheWall() {
  struct Low: FreeSpace {
    let open: Bool
    var ceiling: Double? { 1.6 }
    func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
      limit: Double) -> Double {
      let q = p + u * limit
      guard max(abs(p.x), abs(q.x)) + h.x < 2.5, max(abs(p.z), abs(q.z)) + h.z < 2.5,
        min(p.y, q.y) - h.y > -0.95, max(p.y, q.y) + h.y < 1.6 else { return 0 }
      return !open && abs(u.x) > 0.5 ? 0 : limit
    }
  }
  for open in [true, false] {
    for drift in [0.06, 0.08, 0.12] {
      var profile = testProfile
      profile.flightSeconds = 2400
      var f = Fixture(core: testCore(profile))
      f.prime()
      f.pose.velocityError = 0.01
      var x = 0.0, v = 0.0, land: Double?
      for tick in 0..<2400 where land == nil {
        let t = Double(tick) / 20
        f.telemetry.receivedAt = 1 + t
        f.telemetry.velocity = [(v * 10).rounded() / 10, 0, 0]
        f.pose.time = 1 + t
        f.pose.body?.position = [x, 0, 0]
        f.pose.velocity = [v, 0, 0]
        let d = f.core.step(now: 1 + t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry,
          pictureAt: 1 + t, space: Low(open: open), appAt: 1 + t, returnSeconds: 0)
        if d.action == .land { land = t }
        v = drift * min(1, t / 4) + d.sticks.right
        x += v / 20
      }
      // Steering hides the growing draught and is charged, until half a metre.
      if open {
        if drift < 0.1 {
          withKnownIssue("Held without LAND before steering had to be confirmed") {
            #expect(land == nil && abs(x) < 0.5)
          }
        }
        #expect(land == nil || abs(x) + drift * 3.2 + 0.1 < 2.5, "\(drift) \(x)") 
      }
      else { #expect(land != nil && abs(x) + drift * 3.2 + 0.1 < 1.2, "\(drift) \(x)") }
    }
  }
}

/// The controller's height may differ by what both fixes can explain.
@Test func joinedHeightLimitFollowsThePoseError() {
  for (sigma, off, moves) in [(0.01, 0.115, true), (0.01, 0.125, false), (0.033, 0.18, true), (0.033, 0.20, false)] {
    var f = Fixture()
    f.prime()
    // The draught of the climb is checked with the good place first.
    _ = f.step(-0.05)
    f.pose.error = sigma
    f.telemetry.height = 1 + off
    f.wish.velocity = [0, 0, -0.2]
    _ = f.step(0)
    #expect((f.step(0.05).sticks.forward > 0) == moves, "\(sigma) \(off)")
  }
}
