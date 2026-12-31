import Foundation
import Testing
@testable import DroneKit

// FC03/43 and 03/55, including DUML framing, sequence and the receiver's yaw rotation.
// Inputs are signed counts on the wire, before conversion to body axes.
private func packet(_ height: Int16 = 10, forward: Int16 = 0, right: Int16 = 0,
  down: Int16 = 0, yaw: Int16 = 0, level: UInt8 = 90, ground: Bool = false,
  order: UInt64 = 1) throws -> Telemetry
{
  var fc = Bytes(repeating: 0, count: 85)
  for (i, word) in [height, forward, right, down, 0, 0, yaw].enumerated() {
    fc[16 + 2*i] = UInt8(truncatingIfNeeded: word)
    fc[17 + 2*i] = UInt8(truncatingIfNeeded: word >> 8)
  }
  fc[30] = 6
  fc[32] = ground ? 0 : 12
  var receiver = Observations(order: order - 1)
  var result: Telemetry?
  for p in [
    DUML(from: 3, to: 2, seq: 1, set: 3, id: 85, body: [0,0,0,0,0,0,0,0,level,0]),
    DUML(from: 3, to: 14, seq: 1, set: 3, id: 67, body: fc),
  ] {
    let frame = try #require(DUML.decode(p.encode()))
    result = receiver.receive(frame, at: 1)
  }
  return try #require(result)
}

@Test func roundedHeightFitsBothSensors() throws {
  var f = Fixture()
  f.prime()
  // 1.03 m + 7 cm pressure drift + 2 cm residual rounds to 1.1.
  // In the other direction 1.03 - 0.09 rounds to 0.9, a 13 cm centre mismatch.
  f.telemetry = try packet(9)
  f.pose.body?.position.y = 0.03
  f.pose.velocity = .zero
  f.pose.velocityError = 0.01
  #expect(f.step(0).sticks.forward > 0)
}

@Test func roundedHeightBoundaryAndBothClocks() throws {
  // Current and launch position each carry 3 x 1 cm. FC pressure contributes
  // 7 + 2 cm, rounding 5 cm, and the untimestamped link up to 375 ms at 1 m/s.
  for (radio, camera) in [(0.0,0.0), (0.125,0.0), (0.0,0.125)] {
    for sign in [-1.0, 1.0] {
      for extra in [-1e-8,1e-8] {
        var f = Fixture()
        f.prime()
        f.telemetry = try packet(sign > 0 ? 3 : 10)
        f.pose.velocity = .zero
        f.pose.velocityError = 0.01
        f.pose.body?.position.y = (sign > 0 ? -0.7 : 0) + sign * (0.06 + 0.14 + 0.375 + radio + camera + extra)
        let step = f.step(1, motion: 1-radio, at: 1-camera)
        #expect((step.reason == .stale) == (extra > 0))
      }
    }
  }
}

@Test func roundedPacketGridAndScale() {
  for yaw in [0.0, 0.7, -2.9] {
    let fc = PacketSpeed(MotionVector(-0.2, 0.1, 0).yawed(-yaw),
      yaw: yaw, bounds: ReadingBounds(), growth: 0.02)
    let edge = -0.29 / 0.91 - 0.02 - 0.03
    #expect(fc.overlaps([edge + 1e-9, 0.1, 0], radius: 0.03))
    #expect(!fc.overlaps([edge - 1e-9, 0.1, 0], radius: 0.03))
    #expect(!fc.overlaps([0.2, 0.1, 0], radius: 0.03))
    #expect(fc.overlaps([-0.2/1.05, 0.1/1.05, 0], radius: 0))
  }
}

@Test func roundedPersistentErrorsDoNotRebase() throws {
  for fault in 0...6 {
    var f = Fixture()
    f.prime()
    f.pose.velocity = .zero
    f.pose.velocityError = 0.01
    var alarm: Double?
    for i in 0...1300 {
      let t = Double(i) / 10
      let drift = Int16((t / 240).rounded())
      let height: Int16 = fault == 5 ? 8 : fault == 6 ? 12 : fault == 2 ? 10 + drift : 10
      f.telemetry = try packet(height, yaw: fault == 3 ? 50 : 0,
        order: UInt64(i + 1))
      switch fault {
      case 0: f.pose.body?.position.y = min(0.15, 0.05*t) // barometer stuck
      case 1: f.pose.body?.position.y = -0.15 // camera wrong
      case 4: f.pose.velocity = [0, 0, -0.01]
      case 5: f.pose.body?.position.y = -0.05 // FC 15 cm low
      case 6: f.pose.body?.position.y = 0 // camera stuck at takeoff hover
      default: break
      }
      let d = f.step(t)
      if d.reason == .stale {
        alarm = t
        #expect(d.sticks == .neutral)
        break
      }
    }
    #expect(alarm != nil, "fault \(fault)")
    if fault == 2 { #expect((alarm ?? 0) > 119) }
  }
}

@Test func roundedBiasNeedsNewPairsAndKeepsItsSign() {
  var watch = BiasWatch()
  func check(_ a: Double, _ b: Double, _ residual: Double) -> Bool {
    watch.accepts(motion: a, fix: b, height: residual, yaw: 0, velocity: nil)
  }
  for i in 0...100 {
    let t = Double(i) / 10
    #expect(check(t, t, i.isMultiple(of: 2) ? 0.1 : -0.1))
    #expect(check(t, t + 0.05, 0.1))
    #expect(check(t + 0.05, t, 0.1))
  }
  for i in 1...9 { _ = check(10 + Double(i)/2, 10 + Double(i)/2, 0.1) }
  #expect(!check(15, 15, 0))
  #expect(!check(18, 18, 0))
}

@Test func roundedDirectionNeedsIndependentProof() throws {
  var f = Fixture()
  f.prime()
  let v = SIMD3(0.051, 0, -0.396)
  f.telemetry = try packet(forward: 4, right: 1)
  f.pose.velocity = v
  f.wish.velocity = v
  f.pose.velocityError = 0.01
  #expect(f.step(0).sticks.forward > 0)
  f = Fixture()
  f.prime()
  f.telemetry = try packet(forward: 2)
  f.pose.velocity = [0, 0, -0.2]
  f.pose.velocityError = 0.55
  #expect(f.step(0).sticks == .neutral)
}

@Test func roundedHeadingCannotBorrowPrecision() throws {
  for fault in 0...4 {
    var f = Fixture()
    f.prime()
    f.pose.velocity = [0, 0, -0.2]
    f.pose.velocityError = 0.001
    f.telemetry = try packet(forward: fault == 0 ? -2 : 2)
    switch fault {
    case 1: f.pose.velocity = nil
    case 2: f.pose.velocity = [0.02, 0, -0.2]
    case 3: f.pose.velocityError = 0.2 * sin(0.1) / 3 + 1e-8
    case 4: f.pose.velocityError = 0.2 * sin(0.1) / 3 - 1e-8
    default: break
    }
    #expect((f.step(0).sticks.forward > 0) == (fault == 4))
  }
}

private struct SideWall: FreeSpace {
  var x: Double
  var ceiling: Double? { 100 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double
  {
    p.x + h.x + limit * max(0, u.x) < x ? limit : 0
  }
}

@Test func roundedZeroHidesSevenCentimetresPerSecond() throws {
  // 7 cm/s with -5% gain error and -2 cm/s residual rounds to zero.
  #expect(((0.07 * 0.95 - 0.02) * 10).rounded() == 0)
  var f = Fixture()
  f.prime()
  f.pose.time = 1
  f.pose.velocity = .zero
  f.pose.velocityError = 0.01
  f.telemetry = try packet()
  let box = hypot(0.1,0.1) + 0.08 + f.pose.sweepBound(age: 0, speed: 0, braking: 0.6, wind: 0)
  func move(_ distance: Double) -> Sticks {
    var core = f.core
    return core.step(now: 1, wish: f.wish, pose: f.pose, telemetry: f.telemetry, pictureAt: 1,
      space: SideWall(x: box + distance), appAt: 1, returnSeconds: 0).sticks
  }
  #expect(move(0.05) == .neutral)
  // Even after the tracker covers its own additional 7.5 cm of drift,
  // the FC set needs a full 2.4 m stop (1.5 m/s, 0.6 m/s²).
  #expect(move(0.075 + 2.39) == .neutral)
  #expect(move(0.075 + 2.41).forward > 0)
}

@Test func roundedLateBrakingAndPower() throws {
  var f = Fixture()
  f.prime()
  f.pose.velocity = [0,0,-0.2]
  f.pose.velocityError = 0.001
  f.telemetry = try packet(forward: 2)
  var late = f
  #expect(f.step(0).sticks.forward > 0)
  #expect(late.step(0.5, motion: 0, at: 0).sticks == .neutral)
  var braking = Fixture()
  braking.prime()
  braking.telemetry = try packet(forward: 2)
  braking.pose.velocity = .zero
  braking.space.ceiling = 3.5
  // The camera has stopped. The FC still reports the old velocity.
  #expect(braking.step(0.5, motion: 0).sticks == .neutral)
  var low = Fixture()
  low.prime()
  low.telemetry = try packet(level: 24)
  #expect(low.step(0).reason == .battery)
}

@Test func roundedGroundAndDescentRequireEvidence() throws {
  let bounds = ReadingBounds()
  #expect(bounds.atRestOnGround(try packet(0, ground: true)))
  #expect(!bounds.atRestOnGround(try packet(0, right: 1, ground: true)))
  #expect(!bounds.atRestOnGround(try packet(2, ground: true)))
  var invalid = try packet(0, ground: true)
  invalid.attitude?.y = .nan
  #expect(!bounds.atRestOnGround(invalid))
  var touchdown = Touchdown()
  _ = touchdown.observe(try packet(30))
  for i in 1...6 {
    var t = try packet(0, ground: true, order: UInt64(i + 1))
    t.receivedAt = 1 + Double(i) / 4
    #expect(touchdown.observe(t) == false)
  }
  var final = try packet(0, ground: true, order: 8)
  final.receivedAt = 2.53
  #expect(touchdown.observe(final) == true)
  var f = Fixture()
  f.prime()
  f.telemetry = try packet()
  #expect(f.step(0, .stop).action == .land)
  f.core.landAccepted(at: 1.01)
  for i in 1...20 {
    f.telemetry = try packet(order: UInt64(i + 1))
    #expect(f.step(Double(i)/4).action != .forceLand)
  }
}

@Test func roundedBoxCornersAndAgeGrowTheStop() {
  var bounds = ReadingBounds()
  bounds.latency = 0
  let v = SIMD3(0.2, -0.3, -0.1)
  let pose = Fixture().pose
  for dt in [0.0, 0.01, 0.5] {
    let p = PacketSpeed(v, yaw: 0, bounds: bounds, growth: bounds.change(dt, testProfile))
    let proof = MotionProof(packet: p, offset: 0, bounds: bounds, pose: pose, age: 0, profile: testProfile)
    let peak = hypot(0.29, hypot(0.39, 0.19)) / 0.91
    #expect(abs(proof.fcMaximum - min(1.5, peak + 3*dt/0.16)) < 1e-12)
  }
}

@Test func roundedCommonGainAndTimeEndpoints() {
  var bounds = ReadingBounds()
  bounds.speedBias = 0
  let packet = PacketSpeed([1,1,0], yaw: 0, bounds: bounds, growth: 0)
  // Both components are separately possible, but not with a common gain.
  #expect(!packet.overlaps([1.14,0.88,0], radius: 0))
  #expect(packet.overlaps([1.14,1.14,0], radius: 0))
  #expect(abs(bounds.latency - 0.375) < 1e-12)
  #expect(abs(bounds.angleError * 180 / .pi - 6.17) < 1e-12)
  #expect(abs(bounds.gauge + bounds.halfPercent - 2.35) < 1e-12)
}

@Test func roundedDirectionNeedsFreshCameraEvenOnAnOpenMap() throws {
  var f = Fixture()
  f.prime()
  f.telemetry = try packet(forward: 2)
  f.pose.velocity = [0,0,-0.2]
  f.pose.velocityError = 0.001
  let open = Corridor()
  func move(radio: Double, camera: Double) -> Sticks {
    var core = f.core
    var pose = f.pose
    pose.time = 2-camera
    var t = f.telemetry
    t.receivedAt = 2-radio
    return core.step(now: 2, wish: f.wish, pose: pose, telemetry: t, pictureAt: 2,
      space: open, appAt: 2, returnSeconds: 0).sticks
  }
  #expect(move(radio: 0, camera: 0).forward > 0)
  #expect(move(radio: 0, camera: 0.01) == .neutral)
  #expect(move(radio: 0.501, camera: 0) == .neutral)
}

@Test func roundedBiasDoesNotCountDuplicates() {
  for repeatFix in [true, false] {
    var alarm = BiasWatch()
    func sample(_ t: Double, _ fix: Double) -> Bool {
      alarm.accepts(motion: t, fix: fix, height: 0.1, yaw: 0, velocity: nil)
    }
    #expect(sample(0,0))
    for i in 1...10 {
      let t = Double(i) / 2
      #expect(sample(repeatFix ? t : 0, repeatFix ? 0 : t))
    }
    #expect(sample(5.1,5.1))
  }
}

@Test func roundedBatteryLowerEndpoint() throws {
  // 25% less 2.35 points and 3.375 s is 41.925 s for a 200 s profile.
  for extra in [-1e-7,1e-7] {
    var f = Fixture()
    f.prime()
    f.telemetry = try packet(level: 25)
    f.space.speed = 1 // Make the explicit route cost exceed the straight-line lower bound.
    f.budget = 1.925 + extra
    #expect((f.step(0).reason == .battery) == (extra > 0))
  }
}

@Test func roundedPositionAndYawThresholds() throws {
  for ticks: Int16 in [338,339] {
    var f = Fixture()
    f.prime()
    f.telemetry = try packet(yaw: ticks)
    // 2 x 6.17 degrees plus 0.375 radians of unreported turn.
    #expect((f.step(0).reason == .stale) == (ticks == 339))
  }
}

@Test func roundedUncertaintyCannotAuthorizeRecovery() throws {
  var f = Fixture()
  f.prime()
  f.core.withdrawArea("yard")
  for i in 1...4 {
    f.telemetry = try packet(order: UInt64(i))
    let d = f.step(Double(i)/10)
    #expect(d.sticks == .neutral && d.action == .none)
  }
}

@Test func roundedCameraCannotOverruleCertainCrossTrackSpeed() throws {
  var f = Fixture()
  f.prime()
  f.telemetry = try packet(right: 2)
  f.pose.velocity = [0,0,-0.2]
  f.pose.velocityError = 0.001
  #expect(f.step(0).sticks == .neutral)
}

@Test func roundedFivePercentGainSurvivesOnlyUntilDriftAccumulates() throws {
  var f = Fixture()
  f.prime()
  let speed = 0.4 / 0.95
  f.pose.velocity = [0,0,-speed]
  f.pose.velocityError = 0.01
  // Both witnesses move enough to rebase several times. An omitted
  // cross-window integral would keep accepting this small signed error.
  for i in 0...51 {
    f.telemetry = try packet(forward: 4, order: UInt64(i+1))
    let time = Double(i) / 10
    f.pose.body?.position.z = -speed * time
    let decision = f.step(time)
    if i == 0 { #expect(decision.sticks.forward > 0) }
    if i >= 50 { #expect(decision.reason == .stale) }
  }
}

@Test func roundedStopsIncludeHeightAndIndependentShaft() throws {
  var f = Fixture()
  f.prime()
  f.telemetry = try packet()
  // 17.05 cm body, safety and pose, 7.5 cm extra speed drift, 240 cm
  // stop, 14 cm pressure and rounding, 3 cm launch and 37.5 cm age.
  var lower = f
  lower.space.ceiling = 3.18
  #expect(lower.step(0).sticks == .neutral)
  f.space.ceiling = 3.2
  #expect(f.step(0).sticks.forward > 0)

  struct NarrowShaft: FreeSpace {
    func landingShaft(at: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft {
      h.x < 1 ? .clear(surfaceHeight: -1, seenAt: 1) : .blocked
    }
    func freeTravel(from: SIMD3<Double>, along: SIMD3<Double>, halfExtents: SIMD3<Double>,
      limit: Double) -> Double { limit }
  }
  var shaft = Fixture()
  shaft.prime()
  shaft.pose.time = 1
  let stop = shaft.core.step(now: 1, wish: shaft.wish, pose: shaft.pose, telemetry: try packet(),
    pictureAt: 1, space: NarrowShaft(), appAt: 1, command: .stop, returnSeconds: 0)
  #expect(stop.action == .none && stop.needsHelp)
}

@Test func roundedOneCountIsNotProofOfDescent() throws {
  var f = Fixture()
  f.prime()
  f.telemetry = try packet()
  #expect(f.step(0, .stop).action == .land)
  f.telemetry = try packet(9, order: 2)
  #expect(f.step(1).action == .land)
  f.telemetry = try packet(6, order: 3)
  #expect(f.step(2).action == .none)
}

@Test func roundedGPSCannotSubstituteForCameraDirection() throws {
  var f = Fixture()
  f.prime()
  f.telemetry = try packet()
  #expect(f.step(0).sticks.forward > 0)
  f.pose.source = .gps
  f.pose.velocity = [0, 0, -0.2]
  f.pose.velocityError = 0.001
  let p = PacketSpeed([0, 0, -0.2], yaw: 0, bounds: ReadingBounds(), growth: 0)
  let proof = MotionProof(packet: p, offset: 0, bounds: ReadingBounds(), pose: f.pose,
    age: 0, profile: testProfile)
  #expect(!proof.permits([0, 0, -1], turning: false))
}
