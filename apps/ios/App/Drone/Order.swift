import DroneExplore
import DroneKit

extension DroneExplorer: OpeningRefusals {}

extension DroneExplorer: FlightExplorer {
  /// Without a suspension, so no new map or mission comes between the wish and its price.
  func order(pose: PoseEstimate, telemetry: Telemetry, now: Double?) -> FlightOrder {
    let space = freeSpace()
    guard let now else {
      return FlightOrder(FlightWish(phase: .hover), space: space, home: currentReturnBudget)
    }
    let wish = self.wish(pose: pose, telemetry: telemetry, now: now)
    // A way home from an older picture starts where the drone no longer is.
    let route = homeRoute?.make(HomeQuote.init)
    return FlightOrder(
      wish, space: space, home: currentReturnBudget, route: route?.time == pose.time ? route : nil)
  }
}
