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
