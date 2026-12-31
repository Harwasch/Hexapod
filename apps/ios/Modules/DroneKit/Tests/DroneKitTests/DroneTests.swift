import Testing

@testable import DroneKit

@Test func sticksStayInRangeAndNeverCarryNonsense() {
  #expect(
    Sticks(right: 4, up: .nan, forward: -.infinity, turn: -9)
      == Sticks(right: 1, up: 0, forward: 0, turn: -1))
}
