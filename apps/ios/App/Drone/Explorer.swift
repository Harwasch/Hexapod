import DroneExplore
import DroneKit
import DroneMission
import Foundation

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

/// The survey of one spin: the doors it has numbered stay numbered over a battery swap.
actor SpinDoors: DoorWatch {
  private var survey: OpeningSurvey?
  private let room: SpinRoom
  private let registrationError: Double
  init(_ room: SpinRoom, registrationError: Double) {
    (self.room, self.registrationError) = (room, registrationError)
  }
  /// Only the pictures count here, not the launch place.
  private func made() -> OpeningSurvey {
    OpeningSurvey(
      spin: SpinScan(
        vertices: [], triangles: [], keyframes: room.frames,
        launch: Pose(position: .zero, rotation: [0, 0, 0, 1])),
      registrationBound: registrationError)
  }
  func look(_ frame: DoorFrame) -> [SeenOpening] {
    if survey == nil { survey = made() }
    return survey?.observe(
      frame.depth, picture: frame.picture, mission: frame.mission, floor: frame.floor,
      kind: .door, profile: frame.profile, now: frame.now) ?? []
  }
}
