import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// Positive offset means the packet samples motion later than the picture.
@Test func timingRequiresExcitationAndFixedPoints() {
  for lag in [-0.11, 0.09] {
    var clock = ExposureClock()
    let initial = clock.sigma
    for i in 0...140 {
      let t = Double(i) / 10
      clock.advance(to: t)
      let v = 0.5 * cos(2 * (t + lag))
      let p = 0.25 * sin(2 * t)
      clock.observe(time: t, position: [p, 0, 0], speed: [v, 0, 0], age: 0, fixed: i > 20)
      if i == 20 {
        #expect(clock.offset == 0 && clock.sigma >= initial)
      }
    }
    #expect(abs(clock.offset - lag) < 0.04)
    #expect(abs(clock.offset - lag) <= 3 * clock.sigma)
    #expect(clock.sigma < initial)
    let known = clock.sigma
    for i in 141...240 {
      let t = Double(i) / 10
      clock.advance(to: t)
      clock.observe(time: t, position: .zero, speed: .zero, age: 0, fixed: true)
    }
    #expect(clock.sigma > known)
    clock.advance(to: 100)
    #expect(clock.sigma >= initial)
  }
}
@Test func corruptTimingDoesNotTeach() {
  var clock = ExposureClock()
  for i in 0..<100 {
    let t = Double(i) / 10
    clock.advance(to: t)
    clock.observe(
      time: t, position: .zero, speed: [Double(i % 2), 0, 0], age: i % 2 == 0 ? .nan : 0.16,
      fixed: true)
  }
  #expect(clock.offset == 0)
  #expect(clock.sigma >= 0.1)
}
