import DroneKit
import Testing

@testable import DroneSupport

@Test func aWordForAnEmptyRoomLastsAMinute() {
  var check = EmptyRoomCheck()
  #expect(!check.holds(now: 10))
  let old = check.say(pressed: 10, now: 11.1, flying: false)
  let early = check.say(pressed: 10, now: 9, flying: false)
  let unknown = check.say(pressed: .nan, now: 10, flying: false)
  #expect(!old && !early && !unknown && !check.holds(now: 11.1))
  let said = check.say(pressed: 10, now: 10.1, flying: false)
  #expect(said && check.holds(now: 70) && !check.holds(now: 70.1) && !check.holds(now: 9))
  check.forget()
  #expect(!check.holds(now: 11))
}

@Test func onlyALookAfterwardsTakesASightingBack() {
  var check = EmptyRoomCheck()
  _ = check.say(pressed: 10, now: 10, flying: false)
  check.saw(now: 12)
  #expect(!check.holds(now: 12) && check.interrupted)
  // On its way when the person was seen, or too quick to have looked.
  let crossed = check.say(pressed: 11.9, now: 12.1, flying: true)
  let hasty = check.say(pressed: 12.4, now: 12.4, flying: true)
  check.forget()
  #expect(!crossed && !hasty && check.interrupted && !check.holds(now: 1000))
  let looked = check.say(pressed: 13, now: 13, flying: true)
  #expect(looked && !check.interrupted)
  // That was for this flight.
  #expect(!check.holds(now: 13))
}

private func asking() async throws -> Stage {
  let s = try await ready(emptyRoom: true)
  try await s.pump { await s.screen.last?.area != nil }
  return s
}
private func say(_ s: Stage) async -> Bool { await s.mission.roomIsEmpty(pressed: s.clock.now) }

@Test func withoutTheSwitchNothingIsAsked() async throws {
  #expect(!EmptyRoom.asks)
  let s = try await flying()
  #expect(await s.screen.last?.asksEmpty == false)
  s.mission.personSeen()
  try await s.pump(for: 0.4)
  await s.aircraft.forgetMotion()
  try await s.pump { await s.aircraft.moved }
  #expect(await s.screen.last?.asksEmpty == false)
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.land()
}

@Test func nobodyInHereComesBeforeTheSlide() async throws {
  let s = try await asking()
  try await s.pump { await s.screen.last?.asksEmpty == true }
  #expect(await s.screen.last?.canLaunch == false)
  #expect(await s.slide() == false)
  #expect(await say(s))
  // Another app was in front.
  s.mission.leftScreen()
  #expect(await s.slide() == false)
  #expect(await s.aircraft.launches == 0)
  #expect(await say(s))
  try await s.pump { await s.screen.last?.canLaunch == true }
  #expect(await s.screen.last?.asksEmpty == false)
  #expect(await s.slide() == true)
  #expect(await s.aircraft.launches == 1)
  await s.aircraft.fly()
  try await s.pump { await s.screen.stage == .explore }
  // Used up, and not asked for in the air.
  #expect(await s.screen.last?.asksEmpty == false)
  #expect(await say(s) == false)
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  try await s.land()
}

@Test func aPersonInSightHoldsTheDroneUntilSomebodyLooked() async throws {
  let s = try await asking()
  #expect(await say(s))
  #expect(await s.slide() == true)
  await s.aircraft.fly()
  try await s.pump { await s.aircraft.moved }
  s.mission.personSeen()
  try await s.pump { await s.screen.last?.asksEmpty == true }
  try await s.pump(for: 0.6)
  #expect(await s.screen.last?.title == "Holding")
  await s.aircraft.forgetMotion()
  // However long nobody is reported, it stays.
  try await s.pump(for: 10)
  #expect(await !s.aircraft.moved)
  #expect(await s.aircraft.lands == 0)
  #expect(await s.screen.last?.asksEmpty == true)
  #expect(await say(s))
  try await s.pump { await s.aircraft.moved }
  #expect(await s.screen.last?.asksEmpty == false)
  // Stop is the same as ever.
  s.mission.personSeen()
  s.mission.stop()
  try await s.pump { await s.aircraft.lands > 0 }
  #expect(await s.screen.last?.asksEmpty == false)
  try await s.land()
}
