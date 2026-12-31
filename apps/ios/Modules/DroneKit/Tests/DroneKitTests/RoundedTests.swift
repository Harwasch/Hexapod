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
  for fault in 0...4 {
    var f = Fixture()
    f.prime()
    f.pose.velocity = .zero
    f.pose.velocityError = 0.01
    var alarm: Double?
    for i in 0...1200 {
      let t = Double(i) / 10
      let drift = Int16((t / 120).rounded())
      f.telemetry = try packet(fault == 2 ? 10 + drift : 10, yaw: fault == 3 ? 50 : 0,
        order: UInt64(i + 1))
      switch fault {
      case 0: f.pose.body?.position.y = min(0.15, 0.05*t) // barometer stuck
      case 1: f.pose.body?.position.y = -0.15 // camera wrong
      case 4: f.pose.velocity = [0, 0, -0.01]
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
    if fault == 2 { #expect((alarm ?? 0) > 59) }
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
