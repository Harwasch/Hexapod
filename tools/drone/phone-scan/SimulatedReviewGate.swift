// Test double only. Never linked to the application.
import Foundation
import DroneKit

final class SimulatedReviewGate: LaunchReviewConsumer {
  private let expected: LaunchReviewContext
  private var retired = false
  private var receipt: LaunchResponse?
  private var last = -Double.infinity

  init(_ expected: LaunchReviewContext) { self.expected = expected }

  func take(_ response: LaunchResponse, current: LaunchReviewContext, at time: Double) -> Bool {
    guard !retired, receipt == nil, current == expected, response.context == current,
      !response.attempted, !response.withdrawn, time >= response.confirmedAt, time < response.expires else { return false }
    response.recordAttempt()
    receipt = response
    last = time
    return true
  }
  func includes(_ current: LaunchReviewContext, _ a: ReviewPoint, _ b: ReviewPoint,
    _ h: ReviewPoint, at time: Double) -> Bool {
    guard current == expected, !retired, let receipt, !receipt.withdrawn,
      time >= last, time < receipt.expires else { end(); return false }
    last = time
    return expected.column.containsClimb(from:a,to:b,half:h)
  }
  func end() { retired = true; receipt = nil }
}
