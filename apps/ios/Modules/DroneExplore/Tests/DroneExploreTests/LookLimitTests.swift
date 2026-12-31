import Testing

@testable import DroneExplore

@Test func aPivotCannotBuyMoreTimeWithSmallYawChanges() {
  var clock = LookLimit()
  clock.begin(at: 3)
  #expect(!clock.abandon(.zero, at: .nan))
  for t in 30..<110 { #expect(!clock.abandon(.zero, at: Double(t) / 10)) }
  #expect(clock.abandon(.zero, at: 11))
  #expect(clock.exclude(at: 12) == [Point.zero])
  #expect(clock.exclude(at: 29).isEmpty)
  #expect(!clock.abandon(.zero, at: 30))
}
