import Testing
@testable import DroneKit

@Test func missingRouteHoldsWithoutCommittingToLand() {
  for percent in [54.0, 79, 82] {
    var f = Fixture()
    f.prime()
    f.space.shaft = .unknown
    f.telemetry.batteryPercent = percent
    f.budget = 30
    #expect(f.step(0).sticks.forward > 0)
    f.budget = nil
    let held = f.step(0.1)
    #expect(held.action == .none && !held.landing && held.sticks == .neutral)
    #expect(held.reason == .noWayHome && held.helpReason == .noWayHome)
    f.budget = 30
    #expect(f.step(0.2).sticks.forward > 0)
  }
}

@Test func noRouteCannotLaunchOrLatchAnExplorerWish() {
  var ground = Fixture()
  ground.prime(launch: false)
  ground.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
    height: 0, velocity: .zero, attitude: .zero)
  ground.budget = nil
  #expect(ground.step(0, .takeOff).action == .none)
  ground.budget = 0
  #expect(ground.step(0.1, .takeOff).action == .takeOff)

  var f = Fixture()
  f.prime()
  f.wish.phase = .done
  f.budget = nil
  #expect(!f.step(0).landing)
  f.wish.phase = .explore
  f.budget = 1
  #expect(f.step(0.1).sticks.forward > 0)
}

@Test func returnCostCannotAuthorizeBlindDescent() {
  var f = Fixture()
  f.prime()
  f.space.shaft = .blocked
  f.budget = 145
  let held = f.step(0)
  #expect(held.reason == .battery && held.landing && held.action == .none)
  #expect(held.helpReason == .somethingBelow)
  f.budget = 0
  #expect(f.step(4).action == .none)
  f.telemetry.batteryPercent = 20
  // Exact reserve must also interrupt a latch between integer seconds on the 20 Hz clock.
  for tick in 81...600 {
    var sample = f
    #expect(sample.step(Double(tick) / 20).action == .land)
  }
}

@Test func ordinaryRetryAlsoRequiresFreshSupport() {
  var f = Fixture()
  f.prime()
  #expect(f.step(0, .land).action == .land)
  f.space.shaft = .clear(surfaceHeight: -1, seenAt: 1)
  #expect(f.step(1).action == .none)
}

@Test func missingRouteHonorsDirectReturnThenHardReserve() {
  var f = Fixture()
  f.prime()
  f.budget = nil
  f.telemetry.batteryPercent = 22 // 44 seconds, reserve 40, vertical return 1 m at 0.5 m/s.
  f.space.shaft = .unknown
  #expect(!f.step(0).landing)
  f.telemetry.batteryPercent = 100
  #expect(!f.step(1.99).landing)
  var clear = f
  clear.space.shaft = nil
  #expect(clear.step(2).action == .land)
  let asking = f.step(2)
  #expect(asking.reason == .battery && asking.landing && asking.needsHelp && asking.action == .none)
  #expect(f.step(3.99).action == .none)
  let forced = f.step(4)
  #expect(forced.action == .land && forced.helpReason == .landingSiteUnverified)
  f.core.landAccepted(at: 5)
  for i in 1...16 {
    let retry = f.step(4 + Double(i) / 4)
    #expect(retry.action == (i.isMultiple(of: 4) ? .land : .none))
    #expect(retry.helpReason == .landingSiteUnverified)
  }
}

@Test func everyHoldYieldsToSafetyOrExplicitPress() {
  for command: FlightGuardCore.OperatorCommand in [.stop, .land, .none] {
    var held = Fixture()
    held.prime()
    held.space.shaft = .unknown
    if command == .none { held.budget = 145 }
    #expect(held.step(0, command).action == .none)
    var silent = held
    #expect(silent.step(3, app: 0).action == .land)
    var lost = held
    lost.pose.state = .lost
    #expect(lost.step(1).action == .none)
    #expect(lost.step(2.99).action == .none)
    #expect(lost.step(3).action == .none)
    var radio = held
    #expect(radio.step(1, motion: 0).action == .none)
    #expect(radio.step(3, motion: 0).action == .land)
    var aircraft = held
    aircraft.telemetry.landingDemanded = true
    #expect(aircraft.step(0.1).action == .land)
    var person = held
    #expect(person.step(0.1, .landHere).action == .land)
    #expect(person.step(1.2).action == .none)
    held.telemetry.batteryPercent = 20
    let urgent = held.step(0.1)
    #expect(urgent.action == .land && urgent.helpReason == .landingSiteUnverified)
  }
}

@Test func takeOffTimeoutWithFreshTrackingNeedsSupport() {
  var f = Fixture()
  f.prime()
  f.telemetry.flight = .takingOff
  f.space.shaft = .unknown
  let held = f.step(8)
  #expect(held.reason == .takeOffTimeout && held.landing && held.needsHelp && held.action == .none)
  f.space.shaft = nil
  #expect(f.step(8.1).action == .land)
}

@Test func randomizedLandingAuthorityAndReserve() {
  // Generate independent histories. Track authority from the inputs alone, never the guard's reason.
  var seed: UInt64 = 0x1a4d
  func pick<T>(_ values: [T]) -> T {
    seed = seed &* 6364136223846793005 &+ 1
    return values[Int(seed >> 32) % values.count]
  }
  var initial = Fixture()
  initial.prime()
  // The draught of the climb is checked. Without that it lands by itself.
  _ = initial.step(-0.05)
  for trial in 0..<1_000 {
    var f = initial
    var emergency = false
    var lossSince: Double?
    for tick in 0...6 {
      let time = Double(tick)
      let command: FlightGuardCore.OperatorCommand = pick([.none, .none, .stop, .land, .landHere])
      f.wish.phase = pick([.explore, .hover, .goHome, .done, .land])
      f.budget = pick([nil, 0, 35, 145, .nan])
      f.space.distance = pick([0, 10])
      let seen = time + f.offset - pick([-0.1, 0, 0.5, 0.51])
      let shaft: LandingShaft = pick([.unknown, .blocked, .clear(surfaceHeight: -1, seenAt: seen)])
      f.space.shaft = shaft
      let lost = pick([false, false, true])
      f.pose.state = lost ? .lost : .locked
      // One fix a second never re-proves the place. The loss deadline runs
      // from the last fix before the first loss.
      if lost { lossSince = lossSince ?? max(0, time - 1) }
      let overdue = time - (lossSince ?? time) >= 5
      let silent = time >= 3 && pick([true, false, false, false])
      let demand = pick([true, false, false, false, false, false])
      f.telemetry.landingDemanded = demand
      let reserve = tick == 6 || pick([false, false, false, false, false, true])
      f.telemetry.batteryPercent = reserve ? 20 : pick([54, 79, 82])
      emergency = emergency || silent || demand || reserve
      let d = f.step(time, command, app: silent ? time - 3 : time)
      let clear = !lost && shaft == .clear(surfaceHeight: -1, seenAt: seen)
        && (0...0.5).contains(time + f.offset - seen)
      if d.action == .land {
        #expect(clear || emergency || overdue || command == .landHere, "trial \(trial), tick \(tick)")
      }
      // One second between samples always permits the next ordinary request.
      if reserve {
        #expect(d.action == .land && d.landing && d.sticks == .neutral, "trial \(trial)")
        if !clear { #expect(d.helpReason == .landingSiteUnverified || d.helpReason == .somethingBelow) }
        break
      }
    }
  }
}

@Test func badWishIsNotPositionLossAndRecoveryResetsTheTimer() {
  var f = Fixture()
  f.prime()
  f.space.shaft = .unknown
  f.wish.turn = .nan
  _ = f.step(0)
  let held = f.step(2)
  #expect(held.landing && held.action == .none && held.needsHelp)
  f.pose.state = .lost
  #expect(f.step(3).action == .none)
  f.pose.state = .locked
  #expect(f.step(4).action == .none)
  f.pose.state = .lost
  #expect(f.step(5).action == .none)
  #expect(f.step(7).action == .none)
  f.pose.state = .locked
  #expect(f.step(8, .stop).action == .none)
}

@Test func contradictoryRadioReportCannotProveTheShaft() {
  var f = Fixture()
  f.prime()
  _ = f.step(0)
  f.telemetry.batteryPercent = 85
  let held = f.step(0.1, .stop, motion: 0)
  #expect(held.action == .none && held.helpReason == .landingSiteUnverified)
  #expect(f.step(0.2).action == .land)
}
