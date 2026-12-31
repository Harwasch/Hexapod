import DroneKit
import Foundation
import Testing

// Known-empty prism about the current centre. No credit for touching unknown air.
private struct Pocket: FreeSpace {
  var half = SIMD3(0.85, 0.72, 0.85)
  var ceiling: Double? = 10
  var speed = 0.5
  func speedLimit(at: SIMD3<Double>, along: SIMD3<Double>) -> Double { speed }
  func freeTravel(from p: SIMD3<Double>, along v: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double
  {
    let centre = SIMD3(0, 0.28, 0)
    for q in [p - centre, p - centre + v * limit] {
      if (SIMD3(abs(q.x), abs(q.y), abs(q.z)) + h - half).max() > 0 { return 0 }
    }
    return limit
  }
}

private struct Hold {
  var flight: Fixture
  var space = Pocket()
  init(simulated: Bool = true) {
    var profile = testProfile
    profile.halfExtents = [0.14, 0.06, 0.14]
    profile.wind = 0.45
    profile.simulated = simulated
    profile.proven = FlightGuardCore.requiredProof
    profile.lens = Lens(fx: 0.55, fy: 0.55 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true)
    profile.fullStick?.braking = 1.2
    profile.flightSeconds = 720
    flight = Fixture(core: testCore(profile))
    flight.prime()
    #expect(flight.step(0).reason == .explorer)
    flight.telemetry.height = 1.28
    flight.pose.body?.position.y = 0.28
    flight.pose.error = 0.0606
    flight.pose.velocity = .zero
    flight.wish = FlightWish(phase: .hover)
    _ = step(280.8)
    _ = step(280.9)
  }

  mutating func step(_ now: Double, age: Double = 0.15, motion: Double? = nil,
    app: Double? = nil, command: FlightGuardCore.OperatorCommand = .none) -> FlightGuardCore.Decision
  {
    flight.telemetry.receivedAt = motion ?? now
    flight.pose.time = now - age
    return flight.core.step(now: now, wish: flight.wish, pose: flight.pose,
      telemetry: flight.telemetry, pictureAt: flight.pose.time, space: space,
      appAt: app ?? now, command: command, returnSeconds: 0)
  }
}

@Test func hoverTurnInPlaceNeedsNoUpwardMotion() {
  var hold = Hold()
  // Zero-speed envelope fits. Inverting a fictitious 1 mm climb inflates
  // its radius past 0.85 m and gives zero travel in every direction.
  let margin = 0.08 + hold.flight.pose.sweepBound(age: 0.15, speed: 0, braking: 1.2, wind: 0.45)
  let radius = hypot(0.14, 0.14) + margin
  #expect(radius < 0.85 && radius + 0.0009 > 0.85)
  #expect(hold.step(281).sticks == .neutral)
  hold.flight.wish = FlightWish(phase: .turn, turn: 0.9, gimbalPitch: -1)
  let decision = hold.step(281.1)
  #expect(decision.reason == .explorer)
  #expect(decision.sticks.turn == 0.04)
}

private func turning() -> Hold {
  var h = Hold()
  h.flight.wish = FlightWish(phase: .turn, turn: -1, gimbalPitch: -1)
  let d = h.step(281)
  #expect(d.sticks.turn < 0 && d.sticks.turn >= -0.04)
  #expect(d.sticks.right == 0 && d.sticks.up == 0 && d.sticks.forward == 0)
  #expect(d.gimbalPitch == nil)
  return h
}

@Test func hoverTurnRejectsMixedAndNonTurnWishes() {
  let original = turning()
  for axis in 0..<3 {
    var h = original
    h.flight.wish.velocity[axis] = .leastNormalMagnitude
    #expect(h.step(281.1).sticks == .neutral)
  }
  for phase in [FlightWish.Phase.hover, .explore, .goHome, .land, .done] {
    var h = original
    h.flight.wish.phase = phase
    #expect(h.step(281.1).sticks == .neutral)
  }
}

@Test func hoverTurnNeedsAllCornersAndCurrentEvidence() {
  let original = turning()
  // Keep one millimetre around the swept corners, then encroach by one.
  let radius = hypot(0.14, 0.14) + 0.6518
  let box = SIMD3(radius, 0.7118, radius)
  var fits = original
  fits.space.half = box + 0.001
  #expect(fits.step(281.1).sticks.turn < 0)
  for axis in 0..<3 {
    var h = original
    h.space.half[axis] = box[axis] - 0.001
    #expect(h.step(281.1).sticks == .neutral)
  }
  for i in 0..<14 {
    var h = original
    switch i {
    case 0: h.flight.pose.error += 0.001
    case 1: h.flight.pose.velocityError += 0.001
    case 2: h.flight.pose.confidence = 0.5
    case 3: h.flight.telemetry.height = 1.5
    case 4: h.flight.telemetry.attitude?.y = 0.2
    case 5: h.flight.pose.source = .gps
    case 6: h.flight.pose.state = .weak
    case 7: h.flight.pose.velocity = [0, 0.002, 0] // even a slow stop must fit
    case 8: h.space.ceiling = nil
    case 9: h.flight.core.withdrawArea("yard")
    case 10: h.space.speed = 0
    case 11: h.space.ceiling = 0.99
    case 12: h.space.ceiling = .infinity
    default: h.space.half = .zero
    }
    #expect(h.step(281.1).sticks == .neutral, "case \(i)")
  }
}

@Test func hoverTurnDoesNotBuyTimeOrPermission() {
  let original = turning()
  let mission = original.flight.core.mission
  var h = original
  var hover = original
  hover.flight.wish = .init(phase: .hover)
  // 0.3 + 720 * (0.90 - 0.20) - 1.28 / 0.5 = 501.74 s even on frozen battery.
  for i in 1...2207 {
    let now = 281 + Double(i) / 10
    let d = h.step(now)
    #expect(!d.landing)
    #expect(!hover.step(now).landing)
    #expect(d.sticks.forward == 0 && d.sticks.up == 0 && d.sticks.right == 0)
  }
  #expect(h.flight.core.mission == mission)
  #expect(h.step(501.72).sticks == .neutral) // a frozen heading cannot buy another turn
  let deadline = h.step(501.8)
  #expect(deadline == hover.step(501.8))
  #expect(deadline.action == .land && deadline.reason == .battery)
  #expect(deadline.sticks == .neutral)
  var lost = original
  lost.flight.pose.state = .lost
  #expect(lost.step(281.1).sticks == .neutral)
  #expect(lost.step(283.1).action == .land)
  lost.flight.pose.state = .locked
  #expect(lost.step(283.2).landing)
}

@Test func hoverTurnYieldsToLandingAndStop() {
  let original = turning()
  for i in 0..<9 {
    var h = original
    var command = FlightGuardCore.OperatorCommand.none
    switch i {
    case 0: h.flight.telemetry.batteryCritical = true
    case 1: h.flight.telemetry.landingDemanded = true
    case 2: h.flight.telemetry.flight = .landing
    case 3: h.flight.telemetry.batteryPercent = 20
    case 4: h.flight.telemetry.confirmationRequestedAt = 281
    case 5: command = .land
    case 6: command = .stop
    case 7: command = .landHere
    default: h.flight.telemetry.landingReason = "return"
    }
    let d = h.step(281.1, command: command)
    #expect(d.sticks == .neutral && d.landing)
    #expect(h.step(281.2).sticks == .neutral)
  }
}

@Test func hoverTurnDelayedAndMissingReports() {
  let original = turning()
  for i in 0..<5 {
    var h = original
    h.space.half = SIMD3(repeating: 3)
    let d = h.step(281.1, age: i == 0 ? 0.6 : i == 1 ? 281.1 - h.flight.pose.time : 0.15,
      motion: i == 2 ? 281 : i == 3 ? 280 : nil, app: i == 4 ? 280.8 : nil)
    #expect(d.sticks == .neutral, "case \(i)")
  }
  var h = original
  #expect(h.step(281.1, age: 0.16).sticks == .neutral)
  #expect(h.step(284, app: 281).action == .land)
}

@Test func hoverTurnChecksBothYawRatesAndDrift() {
  let original = turning()
  for i in 0..<5 {
    var h = original
    h.space.half = SIMD3(repeating: 3)
    h.flight.wish.turn = 0.04 // below the ordinary large-turn brake threshold
    switch i {
    case 0: h.flight.telemetry.attitude?.y = 0.006
    case 1: h.flight.pose.body?.rotation = [0, sin(-0.003), 0, cos(-0.003)]
    case 2: h.flight.telemetry.velocity = [0.031, 0, 0]
    case 3: h.flight.pose.velocity = [0, -0.031, 0]
    default: h.flight.pose.body?.position.x = 0.004
    }
    #expect(h.step(281.1).sticks == .neutral, "case \(i)")
  }
}

@Test func hoverTurnDraughtsAndOffsetPivot() {
  let original = turning()
  for k in [1.0, 3.0] {
    var h = original
    h.space.half = SIMD3(repeating: 3)
    h.flight.wish.turn = 0.04
    // Same gust target and velocity response as SimulatedDrone.move.
    let target = SIMD3(0.34, 0, -0.12) * k
    var v = SIMD3<Double>.zero
    for _ in 0..<5 { v += (target - v) * (0.01 / 0.16) }
    h.flight.telemetry.velocity = v
    #expect(h.step(281.05).sticks == .neutral)
  }
  var h = original
  // A centre 9 cm from the pivot moves 0.36 mm in 100 ms.
  let angle = 0.004
  h.flight.pose.body?.position.x = 0.09 * sin(angle)
  h.flight.pose.body?.position.z -= 0.09 * (1 - cos(angle))
  h.flight.pose.body?.rotation = [0, sin(-angle / 2), 0, cos(angle / 2)]
  h.flight.telemetry.attitude?.y = angle
  #expect(h.step(281.1).sticks == .neutral)
}

@Test func hoverTurnRechecksAfterNewEvidence() {
  var h = turning()
  h.space.half = SIMD3(repeating: 3)
  h.flight.wish.turn = -0.09
  h.flight.telemetry.attitude?.y = -0.004
  h.flight.pose.body?.rotation = [0, sin(0.002), 0, cos(0.002)]
  #expect(h.step(281.1).sticks.turn == -0.04)
  var gps = h
  gps.flight.pose.source = .gps
  #expect(gps.step(281.2).sticks == .neutral)
  var absent = h
  absent.flight.pose.velocity = nil
  #expect(absent.step(281.2).sticks == .neutral)
  var lost = h
  lost.flight.pose.state = .lost
  #expect(lost.step(281.2).sticks == .neutral)
  lost.flight.pose.state = .locked
  #expect(lost.step(281.3).sticks == .neutral)
  #expect(lost.step(281.4).sticks == .neutral)
  #expect(lost.step(281.6).sticks.turn < 0)
  h.flight.wish = FlightWish(phase: .explore, velocity: [0, 0, -0.2])
  h.space.half = .zero
  #expect(h.step(281.2).sticks == .neutral)
}

@Test func hoverTurnNeedsIndependentSamplesAndSimulatorEvidence() {
  var h = turning()
  #expect(h.step(281.7).sticks == .neutral)
  var still = turning()
  still.flight.wish.turn = 0
  #expect(still.step(281.1).reason == .blocked)
  var hardware = Hold(simulated: false)
  hardware.flight.wish = .init(phase: .turn, turn: 0.04)
  #expect(hardware.step(281).sticks == .neutral)
}

@Test func hoverTurnCannotWaiveLaunchOrDiversionClearance() {
  var f = Fixture()
  f.prime(launch: false)
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false,
    batteryPercent: 90, height: 0, velocity: .zero, attitude: .zero)
  f.wish = FlightWish(phase: .turn, turn: 0.04)
  f.space.distance = 0
  _ = f.step(0)
  #expect(f.step(0.3, .takeOff).action == .none)

  var h = turning().flight
  h.offset = 0
  h.space.shaft = .blocked
  h.space.spot = [0.25, 0.28, 0]
  let diversion = h.step(281.1, .land)
  #expect(diversion.landing && diversion.sticks.turn == 0 && diversion.sticks.right > 0)
}

@Test func hoverTurnOneRevolutionAcrossPausesAndReversals() {
  var h = Hold()
  var commanded = 0.0
  var yaw = 0.0
  for tick in 0..<2100 {
    let now = 281 + Double(tick) / 10
    h.flight.telemetry.attitude?.y = atan2(sin(yaw), cos(yaw))
    h.flight.pose.body?.rotation = [0, sin(-yaw / 2), 0, cos(yaw / 2)]
    let sign = tick < 1000 ? 1.0 : -1.0
    h.flight.wish = tick % 100 == 99 ? .init(phase: .hover) : .init(phase: .turn, turn: sign)
    let d = h.step(now)
    yaw += 0.1 * d.sticks.turn
    commanded += 0.1 * abs(d.sticks.turn)
    #expect(!d.landing)
  }
  #expect(commanded > 6.2 && commanded <= 2 * Double.pi)
  h.flight.wish = .init(phase: .turn, turn: 1)
  #expect(h.step(491).sticks == .neutral)

  // Prove a vertical move without widening the original horizontal pinch.
  var moving = h
  moving.space.half.y = 3
  moving.flight.wish = .init(phase: .explore, velocity: [0, 0.1, 0], turn: 0.01)
  moving.flight.telemetry.velocity = [0, 0.1, 0]
  moving.flight.pose.velocity = moving.flight.telemetry.velocity
  for i in 1...50 {
    moving.flight.pose.body?.position.y += 0.01
    moving.flight.telemetry.height? += 0.01
    let d = moving.step(491 + 0.1 * Double(i), age: 0.02)
    #expect(d.sticks.up > 0)
    if i == 2 { #expect(d.sticks.turn == 0) }
    if i == 50 { #expect(d.sticks.turn > 0) }
  }

  // A younger picture may fit but proves no additional air.
  h.flight.wish = .init(phase: .hover)
  _ = h.step(491.1, age: 0.1)
  h.flight.wish = .init(phase: .turn, turn: 1)
  let retry = h.step(491.2, age: 0.1)
  #expect(retry.reason == .blocked && retry.sticks == .neutral)
  h.flight.wish = .init(phase: .explore, turn: 0.9)
  #expect(h.step(491.25, age: 0.1).sticks == .neutral)
  h.flight.wish = .init(phase: .hover)
  h.space.half = SIMD3(repeating: 3)
  _ = h.step(491.3)
  h.space = Pocket()
  h.flight.wish = .init(phase: .turn, turn: 1)
  #expect(h.step(491.4).sticks.turn > 0)
}

@Test func hoverTurnCountsMeasuredAngleEvenWithTinyRequests() {
  var h = Hold()
  h.flight.wish = .init(phase: .turn, turn: 0.001)
  for tick in 0...1600 {
    let yaw = 0.004 * Double(tick)
    h.flight.telemetry.attitude?.y = atan2(sin(yaw), cos(yaw))
    h.flight.pose.body?.rotation = [0, sin(-yaw / 2), 0, cos(yaw / 2)]
    let d = h.step(281 + Double(tick) / 10)
    if tick == 0 { #expect(d.sticks.turn > 0) }
    if tick == 1600 { #expect(d.sticks == .neutral && !d.landing) }
  }
}
