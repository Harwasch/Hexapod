import Testing
@testable import DroneExplore

@Test func recoveryCannotOutliveTheAttemptOrSpendReturnTime() {
  #expect(Recovery.canKeepGoal(now: 11, firstDeadline:10, spare:100))
  #expect(!Recovery.canKeepGoal(now:16.5, firstDeadline:10, spare:100))
  #expect(!Recovery.canKeepGoal(now:11, firstDeadline:10, spare:50))
  #expect(!Recovery.canKeepGoal(now:11, firstDeadline:0, spare:100))
  #expect(!Recovery.canKeepGoal(now:.nan, firstDeadline:10, spare:100))
}
