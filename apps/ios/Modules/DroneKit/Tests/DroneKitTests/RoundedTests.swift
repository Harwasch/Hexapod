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
  // Agreement prevents loss of position. The 13 cm residual still
  // exceeds the separate 12 cm movement limit.
  #expect(f.step(0).reason == .blocked)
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
  for fault in 0...4 {
    var f = Fixture()
    f.prime()
    f.pose.velocity = .zero
    f.pose.velocityError = 0.01
    var alarm: Double?
    for i in 0...1200 {
      let t = Double(i) / 10
      let drift = Int16((t / 60).rounded())
      f.telemetry = try packet(fault == 2 ? 10 + drift : 10, yaw: fault == 3 ? 140 : 0,
        order: UInt64(i + 1))
      switch fault {
      case 0: f.pose.body?.position.y = min(0.15, 0.05*t) // barometer stuck
      case 1: f.pose.body?.position.y = -0.15 // camera wrong
      case 4: f.pose.velocity = [0, 0, -0.11]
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
    if fault == 2 { #expect((alarm ?? 0) > 89) }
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

@Test func roundedHonestCentimetreCannotLatchStale() throws {
  var f = Fixture()
  f.prime()
  f.wish.phase = .hover
  f.pose.velocity = [0.01,0,0]
  f.pose.velocityError = 0.01
  var first: Double?
  var landed: Double?
  for i in 0...600 {
    let t = Double(i) / 10
    f.telemetry = try packet(order: UInt64(i + 1))
    let result = f.step(t)
    if result.reason == .stale && first == nil { first = t }
    if result.landing { landed = t; break }
  }
  #expect(first == nil)
  #expect(landed == nil)
}

@Test func roundedJustOutsideCellTripsAndRequiresProvedRecovery() throws {
  let b = ReadingBounds()
  for sign in [-1.0, 1.0] {
    var f = Fixture()
    f.prime()
    f.wish.phase = .hover
    f.pose.velocityError = 0.01
    let edge = b.component(0).upperBound
    var first: Double?
    for i in 0...40 {
      let t = Double(i) / 10
      f.telemetry = try packet(order: UInt64(i + 1))
      f.pose.velocity = [0,sign * (edge + 0.005),0]
      let d = f.step(t)
      if d.reason == .stale {
        #expect(d.sticks == .neutral)
        first = t
        break
      }
    }
    // 0.5 cm/s beyond the edge, sustained for 2 s after 320 ms skew.
    // First pair at 0, first signed sample at 0.1, then 10 Hz.
    let trip = try #require(first)
    #expect((2.4...2.5).contains(trip))
    for i in 1...13 {
      f.telemetry = try packet(order: UInt64(300 + i))
      f.pose.velocity = .zero
      // The fourth fix is locked but fails position continuity.
      f.pose.body?.position.x = i == 4 ? 1 : 0
      let d = f.step(trip + Double(i)/10)
      if i <= 10 { #expect(d.reason == .stale) }
      #expect(!d.landing)
    }
    // The joined hold asks for half a second of proved fixes on top.
    f.telemetry = try packet(order: 400)
    _ = f.step(trip + 1.4)
    f.telemetry = try packet(order: 401)
    _ = f.step(trip + 1.5)
    f.telemetry = try packet(order: 402)
    #expect(f.step(trip + 1.6).reason == .explorer)
  }
}

@Test func roundedRecoveryCannotBorrowTime() {
  for mode in 0...5 {
    var bias = BiasWatch()
    func check(_ t: Double, fix: Double? = nil, v: MotionVector? = .zero,
      height: Double = 0, yaw: Double = 0) -> Bool {
      bias.accepts(motion: t, fix: fix ?? t, height: height, yaw: yaw, velocity: v)
    }
    #expect(check(0))
    #expect(check(0.25, v: [0.5,0,0], height: 2, yaw: 2))
    #expect(!check(0.5, v: [0.5,0,0], height: 2, yaw: 2))
    #expect(!check(0.75))
    switch mode {
    case 0: #expect(!check(1, v: [0.001,0,0]))
    case 1: #expect(!check(1, v: nil))
    case 2: #expect(!check(1, height: -0.001))
    case 3: #expect(!check(1, yaw: 0.001))
    case 4:
      let accepted = bias.unproved()
      #expect(!accepted)
    default:
      #expect(!check(1.25, fix: 0.75))
      #expect(!check(1.5))
      #expect(!check(1.75))
      #expect(check(2.25))
      continue
    }
    #expect(!check(1.25))
    #expect(!check(1.5))
    #expect(check(1.75))
    #expect(check(2))
  }
}

@Test func roundedCompatibleGainHeightAndHeadingDoNotAccumulate() throws {
  var f = Fixture()
  f.prime()
  let speed = 0.4 / 0.95
  f.pose.velocity = [0,0,-speed]
  for i in 0...120 {
    f.telemetry = try packet(11, forward: 4, yaw: 50, order: UInt64(i + 1))
    let time = Double(i) / 10
    f.pose.body?.position.z = -speed * time
    let d = f.step(time)
    #expect(d.reason != .stale && !d.landing)
  }
}

@Test func roundedAuthorityIsIndependentOfAgreement() {
  for gap in [0.06, 0.51] {
    for fault in 0...6 {
      var f = Fixture()
      f.prime()
      f.pose.error = 0.01
      f.pose.velocity = .zero
      f.pose.velocityError = 0.02
      #expect(f.step(0).sticks.forward > 0)
      // Lost position holds inside proved air first. A room bounds the wait.
      f.space.halfWidth = 1
      var landed = false
      for i in 1...200 {
        let t = Double(i)/20
        let fix = (t / gap).rounded(.down) * gap
        let sign = Int(t / (fault == 3 ? 0.5 : 1)).isMultiple(of: 2) ? 1.0 : -1.0
        switch fault {
        case 0: f.telemetry.height = 1.121
        case 1: f.telemetry.height = 1.15
        case 2: f.telemetry.height = 1.5
        case 3,4: f.telemetry.height = 1 + sign * 0.3
        case 5: f.telemetry.attitude?.y = 25 * .pi/180
        default: f.telemetry.attitude?.y = 0.15001
        }
        let d = f.step(t, at: fix)
        if d.sticks != .neutral {
          Issue.record("Authorized fault \(fault) at \(t)")
          break
        }
        if d.action == .land { landed = true; break }
      }
      if fault == 2 || fault == 5 { #expect(landed) }
    }
  }
}

@Test func roundedSatelliteSpeedLimitOnFirstSample() {
  for x in [0.3,0.35,0.350001,2] {
    var f = Fixture()
    f.prime()
    f.pose.velocity = .zero
    _ = f.step(0)
    f.pose.source = .gps
    f.pose.velocity = [x,0,-0.2]
    f.pose.velocityError = 0.05
    f.telemetry.velocity = [0,0,-0.2]
    #expect((f.step(0.1).reason == .stale) == (x > 0.35))
  }
}

@Test func roundedDelayCannotAccumulateOnTour() {
  var w = BiasWatch()
  for i in 0...2400 {
    let time = Double(i) / 20
    // One-sided onset transients once per second. Integrating the
    // centres would exceed the displacement budget in the first second.
    let v: MotionVector = i % 20 < 8 ? [0.3,0,0] : .zero
    let accepted = w.accepts(motion: time, fix: time, height: 0, yaw: 0, velocity: v, skew: 0.46)
    #expect(accepted)
  }
}

@Test func roundedLargeGapIsNotEvidenceOfRecovery() {
  for axis in 0..<3 {
    var w = BiasWatch()
    let initial = w.accepts(motion: 0, fix: 0, height: 0, yaw: 0, velocity: .zero)
    #expect(initial)
    for i in 1...10 {
      let t = Double(i) * 0.51
      let x = i == 1 ? 0.01 : 0
      let ok = w.accepts(motion: t, fix: t, height: axis == 0 ? x : 0,
        yaw: axis == 1 ? x : 0, velocity: [0,0,axis == 2 ? x : 0])
      #expect(!ok)
    }
  }
}

@Test func roundedSkewAccountsForBothReceipts() {
  let b = ReadingBounds()
  #expect(abs(b.pairSkew(motion: 1, fix: 1) - 0.32) < 1e-12)
  #expect(abs(b.pairSkew(motion: 1, fix: 1.2) - 0.52) < 1e-12)
  #expect(abs(b.pairSkew(motion: 1.2, fix: 1) - 0.26) < 1e-12)
}

@Test func roundedWitnessChargesAWholeDisagreement() {
  // A short rightward move followed by 4 cm/s forward. The second
  // velocity is inside the zero bin. Both sources see the first move.
  var f = Fixture()
  f.prime()
  f.pose.velocityError = 0.01
  f.wish.phase = .hover
  for i in 0...35 {
    let t = Double(i) / 10
    f.telemetry.velocity = [i == 1 || i == 2 ? 0.1 : 0,0,0]
    f.pose.velocity = i < 5 ? f.telemetry.velocity : [0,0,-0.04]
    f.pose.body?.position = [min(0.02, max(0,t - 0.05)*0.1),0,-max(0,t-0.5)*0.04]
    let d = f.step(t)
    if d.reason == .stale { Issue.record("Lost position at \(t)"); return }
  }
  // This 12 cm FC registration miss also belongs to the last reliable
  // exposure. Losing the camera cannot give that clearance back.
  for width in [0.4, 0.46] {
    var outage = f
    outage.pose.state = .lost
    outage.space.halfWidth = width
    let held = outage.step(3.6)
    #expect(held.action == .none && held.sticks == .neutral)
    #expect(held.needsHelp && held.landing == (width < 0.44))
  }
  // Nominal picture radius 27 cm plus 2 cm surface and registration
  // error fits. Adding the 12 cm miss exceeds the 40 cm square.
  for state: Telemetry.Flight in [.flying, .landing] {
    var pad = f
    pad.telemetry.flight = state
    let refused = pad.step(3.5, .stop)
    #expect(refused.helpReason == .landingSiteUnverified)
    #expect((refused.action == .land) == (state == .landing))
  }
  f.wish.phase = .explore
  f.wish.velocity = [0,0,-0.2]
  let baseline = hypot(0.1,0.1) + 0.08 + f.pose.sweepBound(age: 0, speed: 0.04,
    braking: 0.6, wind: 0)
  for extra in [0.10, 0.25] {
    var core = f.core
    let step = core.step(now: 4.5, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: 4.5, space: RoundedWall(limit: baseline + extra), appAt: 4.5, returnSeconds: 0)
    #expect((step.sticks == .neutral) == (extra < 0.12))
  }
}

private struct RoundedWall: FreeSpace {
  let limit: Double
  var ceiling: Double? { 10 }
  func freeTravel(from: MotionVector, along: MotionVector, halfExtents: MotionVector,
    limit: Double) -> Double { halfExtents.x > self.limit ? 0 : limit }
}

@Test func roundedHeadingStillPaysBothEndpointsAndSampleAges() {
  // Both yaw readings have 6.12 degrees of drift and noise and half
  // a tenth-degree count. The test profile permits one radian/s.
  for sign in [-1.0, 1.0] {
    for delta in [-1e-6, 1e-6] {
      var f = Fixture()
      f.prime()
      f.telemetry.attitude?.y = sign * (2 * 6.17 * .pi / 180 + 0.375 + 0.1 + 0.2 + delta)
      let result = f.step(1, motion: 0.9, at: 0.8)
      #expect(result.reason == (delta > 0 ? .stale : .blocked))
      #expect(result.sticks == .neutral)
    }
  }
}

@Test func roundedPacketCannotMixIndependentGainsOrSkipLag() {
  let b = ReadingBounds()
  let grid = PacketSpeed([1,0,1], yaw: 0, bounds: b, growth: 0)
  // Each coordinate can agree separately, but their gain ranges are disjoint.
  #expect(b.component(1).contains(0.85) && b.component(1).contains(1.15))
  #expect(!grid.overlaps([0.85,0,1.15], radius: 0))
  // Half a response interval permits a full cap worth of speed change.
  let peak = max(0.6, testProfile.speedCap) + testProfile.wind
  #expect(b.change(0.08, testProfile) == peak)
  #expect(b.change(0.32, testProfile) == 2 * peak)
}
