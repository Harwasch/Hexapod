import DroneKit
import DroneSimulated
import Testing

@testable import Sortie

private let pad = SIMD3<Double>(0, 2, 0)

// Supply every picture until just before the four-second tap.
private func stand(_ person: LandingPerson, in world: SimulatedWorld, from start: Double = 0) {
  for i in 0..<80 {
    #expect(!person.look(now: start + Double(i) / 20, place: pad, truth: pad, world: world))
  }
}

@Test func onlyTheCurrentPadCanReceiveOneAnswer() throws {
  let world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  let next = pad + SIMD3(0.31, 0, 0)
  stand(person, in: world, from: 1)
  #expect(!person.look(now: 5, place: next, truth: next, world: world))
  #expect(!person.look(now: 9, place: nil, truth: next, world: world))
  stand(person, in: world, from: 10)
  #expect(person.look(now: 14, place: pad, truth: pad, world: world))
  #expect(!person.look(now: 20, place: next, truth: next, world: world))
  #expect(!person.look(now: 24, place: next, truth: next, world: world))
  #expect(person.events.map(\.kind) == ["ask", "withdraw", "ask", "withdraw", "ask", "yes"])
  let fresh = try LandingPerson("yes:4")
  #expect(!fresh.look(now: 24, place: pad, truth: pad, world: world))
}

@Test func silenceAndWaitNeverClearEvenAnEmptyPad() throws {
  let world = SimulatedWorld(home: 1)
  for policy in ["none", "no"] {
    let person = try LandingPerson(policy)
    for second in 1...440 {
      #expect(!person.look(now: Double(second), place: pad, truth: pad, world: world))
    }
    #expect(person.events.filter { $0.kind != "renew" }.count == (policy == "none" ? 1 : 148))
  }
  #expect(throws: DroneFailure.self) { try LandingPerson("yes:nan") }
}

@Test func thePersonChecksTheTrueShaftAtTheTap() throws {
  var world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  stand(person, in: world, from: 1)
  world.movePerson(to: .zero)
  #expect(!person.look(now: 5, place: pad, truth: pad, world: world))
  #expect(person.events.last?.kind == "no" && person.events.last?.clear == false)
  world.movePerson(to: nil)
  #expect(!person.look(now: 9, place: pad, truth: pad, world: world))
  #expect(person.events.count == 2)
  #expect(!LandingPerson.clear(world, at: [.nan, 1, 0]))
  #expect(!LandingPerson.clear(world, at: [50, 1, 0]))
}

private struct Blocked: FreeSpace {
  var ceiling: Double? { 3 }
  func landingShaft(at: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft { .blocked }
  func freeTravel(
    from: SIMD3<Double>, along: SIMD3<Double>, halfExtents: SIMD3<Double>,
    limit: Double
  ) -> Double { 0 }
}

@Test func someoneWalkingUnderAfterYesCannotReceiveASecondConfirmation() throws {
  var world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  var core = FlightGuardCore(profile: SimulatedWorld.profile)
  func tick(_ now: Double, waiting: Bool) -> FlightGuardCore.Decision {
    let press = person.look(now: now, place: pad, truth: pad, world: world)
    let telemetry = Telemetry(
      receivedAt: now, flight: waiting ? .landing : .flying, motorsOn: true,
      batteryPercent: 90, height: 2, velocity: .zero, attitude: .zero,
      confirmationRequestedAt: waiting ? now : nil)
    return core.step(
      now: now, wish: FlightWish(phase: .land), pose: PoseEstimate(time: now, state: .lost),
      telemetry: telemetry, pictureAt: now, space: Blocked(), appAt: now,
      command: press ? .landHere : .none)
  }
  stand(person, in: world, from: 1)
  let first = tick(5, waiting: false)
  #expect(first.action == .land && first.reason == .operatorLand)
  core.landAccepted(at: 5)
  world.movePerson(to: .zero)
  #expect(!LandingPerson.clear(world, at: pad))
  let blocked = tick(5.1, waiting: true)
  #expect(blocked.action == .none && blocked.helpReason == .confirmationRequested)
  #expect(person.events.map(\.kind) == ["ask", "yes"])
}

@Test func repeatedBriefGapsKeepOneLandingQuestionAndOneTap() throws {
  let world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  var accepted = [Int]()
  for tick in 0...120 {
    let missing = tick >= 20 && tick % 20 < 4
    if person.look(now: Double(tick) / 20, place: missing ? nil : pad, truth: pad, world: world) {
      accepted.append(tick)
    }
  }
  #expect(accepted == [84])
  #expect(person.events.map(\.kind) == ["ask", "yes"])
  #expect(person.events.compactMap(\.id) == [1, 1])
  #expect(person.events.last?.pressed == 4)
}

@Test func aLongGapExpiresEvenIfTheNextTickIsAValidFix() throws {
  let world = SimulatedWorld(home: 1)
  for duration in [1.0, 1.1] {
    let person = try LandingPerson("yes:4")
    stand(person, in: world)
    #expect(!person.look(now: 4, place: nil, truth: pad, world: world))
    let sent = person.look(now: 3.95 + duration, place: pad, truth: pad, world: world)
    #expect(sent == (duration == 1))
    if !sent {
      #expect(person.events.map(\.kind) == ["ask", "withdraw", "ask"])
      #expect(person.events[1].reason == "position gap")
      #expect(person.events.compactMap(\.id) == [1, 1, 2])
    }
  }
}

@Test func movementOrStopCancelsAHeldTapEvenIfTheDroneComesBack() throws {
  let world = SimulatedWorld(home: 1)
  for stop in [true, false] {
    let person = try LandingPerson("yes:4")
    stand(person, in: world)
    #expect(!person.look(now: 4, place: nil, truth: pad, world: world))
    let position = stop ? pad : pad + SIMD3(0, 0, 0.31)
    #expect(!person.look(now: 4.1, place: nil, truth: position, world: world, stopped: stop))
    #expect(person.events.last?.reason == (stop ? "stop" : "move"))
    #expect(person.events.last?.pressed == 4)
    #expect(!person.look(now: 4.2, place: pad, truth: pad, world: world))
    #expect(person.events.last?.id == 2)
  }
}

@Test func aHeldTapChecksTheGroundAgainWhenTheFixReturns() throws {
  var world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  stand(person, in: world)
  #expect(!person.look(now: 4, place: nil, truth: pad, world: world))
  world.movePerson(to: .zero)
  #expect(!person.look(now: 4.2, place: pad, truth: pad, world: world))
  #expect(person.events.last?.kind == "no")
}

@Test func thePictureClockAndTheWishBothMatter() throws {
  let world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  stand(person, in: world)
  #expect(!person.look(now: 4, place: pad, truth: pad, world: world, wanted: false))
  #expect(person.look(now: 4.2, place: pad, truth: pad, world: world))

  let old = try LandingPerson("yes:4")
  stand(old, in: world)
  #expect(!old.look(now: 4, place: pad, truth: pad, world: world, picture: 3.4))
  #expect(!old.look(now: 4.4, place: pad, truth: pad, world: world, picture: 3.95, wanted: false))
  #expect(!old.look(now: 5, place: pad, truth: pad, world: world))
  #expect(old.events.compactMap(\.reason) == ["position gap"])
}

@Test func idRenewsOnlyWithoutAHeldLandingTap() throws {
  let world = SimulatedWorld(home: 1)
  for delay in [10, 11] {
    let person = try LandingPerson("yes:\(delay)")
    for i in 0..<200 {
      #expect(!person.look(now: Double(i) / 20, place: pad, truth: pad, world: world))
    }
    #expect(!person.look(now: 10, place: nil, truth: pad, world: world))
    let released = person.look(now: 10.2, place: pad, truth: pad, world: world)
    if delay == 10 {
      #expect(released && person.events.last?.id == 1)
    } else {
      #expect(!released && person.events.last?.kind == "renew")
      #expect(person.look(now: 11, place: pad, truth: pad, world: world))
      #expect(person.events.last?.id == 2)
    }
  }
}

@Test func guardRecoveryCannotExtendTheHeldTapClock() throws {
  let world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  stand(person, in: world)
  #expect(!person.look(now: 4, place: nil, truth: pad, world: world))
  #expect(!person.look(now: 4.8, place: pad, truth: pad, world: world, ready: false))
  #expect(!person.look(now: 5.05, place: pad, truth: pad, world: world))
  #expect(person.events.map(\.kind) == ["ask", "expired"])
  #expect(person.events.last?.id == 1)
}

@Test func missingLandingWishCannotCarryATapIntoALaterLanding() throws {
  let person = try LandingPerson("yes:4")
  let world = SimulatedWorld(home: 1)
  stand(person, in: world)
  #expect(!person.look(now: 4, place: pad, truth: pad, world: world, wanted: false))
  #expect(!person.look(now: 5.05, place: pad, truth: pad, world: world))
  #expect(person.events.compactMap(\.reason) == ["wish gap"])
  #expect(person.events.last?.id == 2)
}
