import DroneKit
import Testing

@testable import DroneExplore

@Test func twoBlockedCommandsChangeGoalButNoOtherDecisionCan() {
  var history = RefusedStation()
  let p = Point(0, 1, 0)
  let move = FlightWish(phase: .explore, velocity: Point(1, 0, 0))
  history.sent(move, goal: p)
  let result10 = history.observe(.blocked, at: 1)
  #expect(!result10)
  let result11 = history.observe(.blocked, at: 1)
  #expect(!result11)  // duplicate feedback
  history.sent(.init(phase: .hover), goal: p)
  let result13 = history.observe(.explorer, at: 2)
  #expect(!result13)
  history.sent(move, goal: p)
  let result15 = history.observe(.blocked, at: 3)
  #expect(result15)
  #expect(history.excludes(p, at: 4))
  #expect(!history.excludes(p, at: 22))
  history.sent(move, goal: p)
  let result19 = history.observe(.blocked, at: 23)
  #expect(!result19)
  history.sent(.init(phase: .turn, turn: 0.5), goal: p)
  let result21 = history.observe(.blocked, at: 24)
  #expect(!result21)
  history.sent(.init(phase: .turn, turn: 0.5), goal: p)
  let result23 = history.observe(.explorer, at: 25)
  #expect(!result23)
  history.sent(.init(phase: .turn, turn: 0.5), goal: p)
  let result25 = history.observe(.blocked, at: 26)
  #expect(!result25)
}
