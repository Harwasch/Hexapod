import Testing

@testable import DroneExplore

@Test func aPivotCannotBuyMoreTimeWithSmallYawChanges() {
  var clock = LookLimit()
  clock.begin(at: 3)
  let result7 = clock.abandon(.zero, at: .nan)
  #expect(!result7)
  for t in 30..<110 {
    let result8 = clock.abandon(.zero, at: Double(t) / 10)
    #expect(!result8)
  }
  let result9 = clock.abandon(.zero, at: 11)
  #expect(result9)
  #expect(clock.exclude(at: 12) == [Point.zero])
  #expect(clock.exclude(at: 29).isEmpty)
  let result12 = clock.abandon(.zero, at: 30)
  #expect(!result12)
}
