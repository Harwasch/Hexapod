import Foundation
import Testing
@testable import DroneKit

private struct Jambs: FreeSpace {
  var halfWidth: Double
  var speed: Double
  var ceiling: Double? { 1.12 }
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { speed }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>,
    halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    // Decline a separate surface survey. Keep full 0.12 m/s wash.
    if u.x == 1 && limit == 0.001 { return 0 }
    let q = p + u * limit
    guard max(abs(p.x), abs(q.x)) + h.x < halfWidth,
      max(abs(p.y), abs(q.y)) + h.y < 1.12 else { return 0 }
    return limit
  }
}

/// A square, steady approach to a centred opening, with no retained yaw,
/// both speed readings aligned and a larger, separately confirmed mission.
/// The nearest faces are the two jambs. The map certifies no air outside.
private struct PassageBudget {
  var speed = 0.20
  var age = 0.074
  var capture = 0.1604
  var rateError = 0.24
  var roomAir = 0.45

  // Independent of the guard helpers. All values are SI, per side.
  var windTime: Double { elapsed + 0.085 }
  var elapsed: Double { age + 0.10 + 0.25 + speed / 0.9 }
  var stop: Double { speed * (age + 0.10 + 0.25) + speed * speed / 1.8 }
  var body: Double {
    let x = 0.0905, z = 0.0885
    return x * cos(0.15) + z * sin(0.15)
      + hypot(x, z) * (1 - cos(0.20)) + 0.032 * sin(0.20)
  }
  var spread: Double { stop * sin(0.15 + 0.1 * (age + 0.63)) }
  var half: Double {
    body + spread + 0.08 + max(capture, 0.03) + (roomAir + 0.12) * windTime + rateError * elapsed
  }

  func moving(halfWidth: Double, halo: Double = 0) -> Bool {
    var profile = neoProfile
    profile.wind = roomAir
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.pose.error = capture / 3
    f.pose.velocityError = rateError / 3
    f.pose.velocity = [0,0,-speed]
    f.telemetry.velocity = f.pose.velocity
    f.wish = .init(phase: .explore, velocity: [0,0,-speed])
    let now = 2.5
    f.pose.time = now - age
    f.telemetry.receivedAt = now
    let decision = f.core.step(now: now, wish: f.wish, pose: f.pose, telemetry: f.telemetry,
      pictureAt: f.pose.time, space: Jambs(halfWidth: halfWidth + halo, speed: speed), appAt: now,
      returnSeconds: 1)
    // With the local cap set to the intended speed, shortening would leave
    // insufficient room for the measured stop. Never count creeping as a pass.
    return decision.sticks.forward == speed / 3
  }

  // Isolate the radial budget outside the metre exclusion. Actual
  // unexpanded doorway trials below must all be refused.
  func measuredHalf() -> Double {
    var lo = 0.0, hi = 1.3
    for _ in 0..<36 {
      let mid = (lo + hi) / 2
      if moving(halfWidth: mid, halo: 1) { hi = mid } else { lo = mid }
    }
    return hi
  }
}

@Test func bufferIsOneFixedStandOff() {
  let p = PassageBudget()
  let residual = p.measuredHalf() - p.body - p.spread - p.capture
    - (p.roomAir + 0.12) * p.windTime - p.rateError * p.elapsed
  #expect(abs(residual - 0.08) < 1e-9)
}

@Test func captureFloorReplacesSmallerErrorsAndIsNotAddedToLargerOnes() {
  for capture in [0.0, 0.02, 0.03, 0.075, 0.1604] {
    let p = PassageBudget(capture: capture)
    let measured = p.measuredHalf() - p.body - p.spread - 0.08
      - (p.roomAir + 0.12) * p.windTime - p.rateError * p.elapsed
    #expect(abs(measured - max(capture, 0.03)) < 1e-9)
  }
}

@Test func roomAirEntersTheEmergencySweepOnce() {
  let calm = PassageBudget(roomAir: 0)
  let draft = PassageBudget()
  let difference = draft.measuredHalf() - calm.measuredHalf()
  #expect(abs(difference - 0.45 * draft.windTime) < 1e-9)
}

@Test func surfaceWashRemainsSeparateEvenWithoutRoomAir() {
  for wind in [0.0, 0.45] {
    let p = PassageBudget(roomAir: wind)
    let measured = p.measuredHalf() - p.body - p.spread - 0.08 - p.capture
      - wind * p.windTime - p.rateError * p.elapsed
    #expect(abs(measured - 0.12 * p.windTime) < 1e-9)
  }
}

@Test func neutralDeadlineAndDeliveryAreOneReactionInterval() {
  let input = StickInput(sticks: Sticks(right: 0, up: 0, forward: 0.1, turn: 0), time: 0)
  let t = Fixture().telemetry
  #expect(input.value(at: 0.249, telemetry: t, profile: testProfile, landing: false) != .neutral)
  #expect(input.value(at: 0.250, telemetry: t, profile: testProfile, landing: false) == .neutral)
  // A last moving packet may still be in transit at 249 ms. Expiry at
  // the sender does not establish that the aircraft has received neutral.
  for age in [0.0, 0.074, 0.091] {
    let p = PassageBudget(age: age)
    let total = (p.measuredHalf() - p.body - p.spread - 0.08 - p.capture - (p.roomAir + 0.12) * 0.085)
      / (p.roomAir + 0.12 + p.rateError)
    #expect(abs(total - age - p.speed / 0.9 - 0.25 - 0.10) < 1e-9)
  }
}

@Test func deliberateDoorPassagesCloseEvenWhenTheFiniteEnvelopeFits() {
  // F's original real-tracker doorway and home samples. Hold the median
  // capture bound fixed while varying age, then pair both marginal P95s.
  for (age, capture) in [(0.074, 0.1604), (0.091, 0.1604), (0.091, 0.2079),
    (0.073, 0.0749), (0.090, 0.0749), (0.090, 0.0927)] {
    for speed in [0.10, 0.15, 0.20, 0.30] {
      for error in [0.24, 0.10, 0.05, 0.03] {
        let p = PassageBudget(speed: speed, age: age, capture: capture, rateError: error)
        let cm = Int(200 * p.half) + 1
        #expect(!p.moving(halfWidth: Double(cm) / 200))
        #expect(p.moving(halfWidth: Double(cm) / 200, halo: 1))
        #expect(!p.moving(halfWidth: Double(cm - 1) / 200, halo: 1))
        #expect(!p.moving(halfWidth: Double(cm - 1) / 200))
        #expect(abs(p.measuredHalf() - p.half) < 1e-9)
        print("Passage", age, capture, speed, error, cm, p.half, p.stop, p.elapsed, p.spread)
      }
    }
  }
}

@Test func zeroOnsetOnlyBoundsTravelWithAnAccelerationCeiling() {
  // Conditional example only. Force is net lateral disturbance on the
  // vehicle, not free-stream wind. Never used to shrink a guard sweep.
  func distance(initial: Double, force: Double) -> Double {
    let mass = 0.160, duration = 0.35, cap = 0.45
    let acceleration = force / mass
    let ramp = min(duration, (cap - initial) / acceleration)
    return initial * ramp + 0.5 * acceleration * ramp * ramp + cap * (duration - ramp)
  }
  let full = 0.45 * 0.35
  // Hypothetical 1 m/s² through neutral or 2 m/s² until the speed cap.
  #expect(abs(distance(initial: 0, force: 0.16) - 0.06125) < 1e-12)
  #expect(abs(distance(initial: 0, force: 0.32) - 0.106875) < 1e-12)
  #expect(distance(initial: 0.45, force: 0.16) == full)
  // For every proposed discount, a finite acceleration from rest
  // violates it unless an independent bound rules that force out.
  for discount in [0.04, 0.01, 0.001] {
    let acceleration = 0.45 * 0.45 / discount
    let reached = distance(initial: 0, force: 0.160 * acceleration)
    #expect(reached > full - discount && reached < full)
  }
}
