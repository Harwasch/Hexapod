import DroneKit
import DroneSimulated
import Testing

@testable import Sortie

private let pad = SIMD3<Double>(0, 2, 0)

@Test func onlyTheCurrentPadCanReceiveOneAnswer() throws {
  let world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  let next = pad + SIMD3(0.31, 0, 0)
  #expect(!person.look(now: 1, place: pad, truth: pad, world: world))
  #expect(!person.look(now: 5, place: next, truth: next, world: world))
  #expect(!person.look(now: 9, place: nil, truth: next, world: world))
  #expect(!person.look(now: 10, place: pad, truth: pad, world: world))
  #expect(!person.look(now: 13.95, place: pad, truth: pad, world: world))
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
    #expect(person.events.count == (policy == "none" ? 1 : 148))
  }
  #expect(throws: DroneFailure.self) { try LandingPerson("yes:nan") }
}

@Test func thePersonChecksTheTrueShaftAtTheTap() throws {
  var world = SimulatedWorld(home: 1)
  let person = try LandingPerson("yes:4")
  #expect(!person.look(now: 1, place: pad, truth: pad, world: world))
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
  #expect(!person.look(now: 1, place: pad, truth: pad, world: world))
  let first = tick(5, waiting: false)
  #expect(first.action == .land && first.reason == .operatorLand)
  core.landAccepted(at: 5)
  world.movePerson(to: .zero)
  #expect(!LandingPerson.clear(world, at: pad))
  let blocked = tick(5.1, waiting: true)
  #expect(blocked.action == .none && blocked.helpReason == .confirmationRequested)
  #expect(person.events.map(\.kind) == ["ask", "yes"])
}
