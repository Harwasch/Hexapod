import DroneKit
import Testing

@testable import DroneExplore

@Test func twoBlockedCommandsChangeGoalButNoOtherDecisionCan() {
  var history = RefusedStation()
  let p = Point(0, 1, 0)
  let move = FlightWish(phase: .explore, velocity: Point(1, 0, 0))
  history.sent(move, goal: p)
  #expect(!history.observe(.blocked, at: 1))
  #expect(!history.observe(.blocked, at: 1))  // duplicate feedback
  history.sent(.init(phase: .hover), goal: p)
  #expect(!history.observe(.explorer, at: 2))
  history.sent(move, goal: p)
  #expect(history.observe(.blocked, at: 3))
  #expect(history.excludes(p, at: 4))
  #expect(!history.excludes(p, at: 22))
  history.sent(move, goal: p)
  #expect(!history.observe(.blocked, at: 23))
  history.sent(.init(phase: .turn, turn: 0.5), goal: p)
  #expect(!history.observe(.blocked, at: 24))
  history.sent(.init(phase: .turn, turn: 0.5), goal: p)
  #expect(!history.observe(.explorer, at: 25))
  history.sent(.init(phase: .turn, turn: 0.5), goal: p)
  #expect(!history.observe(.blocked, at: 26))
}
