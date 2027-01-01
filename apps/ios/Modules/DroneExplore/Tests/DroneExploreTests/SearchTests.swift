import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private let start = Point(0.45, 1.26, 0)
private let home = SimulatedWorld(home: 1, seed: 2).launch.position + Point(0, 1.2, 0)

private func picture(
  _ explorer: isolated DroneExplorer, _ i: Int,
  uncertainSpeed: Bool = false, battery: Double = 94
) -> FlightWish {
  let t = Double(i) / 10
  let body = SimulatedWorld.pose(at: start, yaw: min(1.6, t))
  let pose = PoseEstimate(
    time: t, state: .locked, body: body, camera: body, velocity: .zero,
    error: 0.02, confidence: 0.92, velocityError: uncertainSpeed ? 1 : 0.05)
  let telemetry = Telemetry(
    receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: battery,
    height: 1.2, velocity: .zero, gimbalPitch: 0)
  return explorer.wish(pose: pose, telemetry: telemetry, now: t)
}

private func beginTurn(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  for i in 0..<16 { _ = picture(explorer, i) }
  let initial = explorer.goalPosition
  #expect(initial == start)
}

@Test func emptyStationSearchIsRetriedOnAFreshPicture() async throws {
  try await emptySearch(DroneExplorer())
}

private func emptySearch(_ explorer: isolated DroneExplorer) throws {
  try beginTurn(explorer)
  // Finish the launch sweep on a picture whose velocity uncertainty
  // prevents even the slow station search from finding a first node.
  let blocked = picture(explorer, 16, uncertainSpeed: true)
  #expect(blocked.phase != .goHome && blocked.phase != .land && blocked.velocity == .zero)
  var moved = false
  for i in 17...35 {
    let wish = picture(explorer, i)
    moved = moved || (wish.phase == .explore && wish.velocity.length > 0)
  }
  #expect(moved)
  let goal = explorer.goalPosition
  #expect(goal != nil && goal != home && goal != start)
}

@Test func emptyStationSearchCannotSpendTheReturnReserve() async throws {
  try await reserveDuringSearch(DroneExplorer())
}

private func reserveDuringSearch(_ explorer: isolated DroneExplorer) throws {
  try beginTurn(explorer)
  _ = picture(explorer, 16, uncertainSpeed: true)
  _ = picture(explorer, 17, battery: 24)
  let goal = explorer.goalPosition
  #expect(goal == home)
}

@Test func anEmptySearchHasAFiniteEnd() async throws {
  try await exhaustedSearch(DroneExplorer())
}

private func exhaustedSearch(_ explorer: isolated DroneExplorer) throws {
  try beginTurn(explorer)
  for i in 16...99 { _ = picture(explorer, i, uncertainSpeed: true) }
  let goal = explorer.goalPosition
  #expect(goal == home)
}
