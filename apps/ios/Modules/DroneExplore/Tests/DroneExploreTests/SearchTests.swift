import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private let start = Point(0.45, 1.26, 0)
private let home = SimulatedWorld(home: 1, seed: 2).launch.position + Point(0, 1.2, 0)

private func picture(
  _ explorer: isolated DroneExplorer, _ i: Int, opposed: Bool = false,
  uncertainSpeed: Bool = false, battery: Double = 94, stationary: Bool = false
) -> FlightWish {
  // Tick 16 is the final confirmation picture of a full level ring.
  // Five degrees per picture, with two observations at each sector.
  let frame = stationary ? i : i + 56
  let t = Double(frame) / 10
  let yaw = stationary ? 0 : 1.6 + Double(min(frame, 72)) * .pi / 36
  let body = SimulatedWorld.pose(at: start, yaw: yaw)
  let v = opposed ? Point(0, 0.05, 0) : .zero
  let pose = PoseEstimate(
    time: t, state: .locked, body: body, camera: body, velocity: v,
    error: 0.02, confidence: 0.92, velocityError: uncertainSpeed ? 1 : 0.05)
  let telemetry = Telemetry(
    receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: battery,
    height: 1.2, velocity: -v, gimbalPitch: 0)
  return explorer.wish(pose: pose, telemetry: telemetry, now: t)
}

private func beginTurn(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  // A fixed level lens isolates the post-turn search in these tests.
  var level = SimulatedWorld.profile
  level.gimbalRange = 0...0
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: level, resume: nil)
  for i in -56..<16 {
    let turn = picture(explorer, i)
    #expect(turn.velocity == .zero)
  }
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

@Test func failedSettlingDefersTheDestinationWithoutAddingAVisit() async throws {
  try await rejectedDestination(DroneExplorer())
}

private func rejectedDestination(_ explorer: isolated DroneExplorer) throws {
  try beginTurn(explorer)
  _ = picture(explorer, 16, opposed: true)
  let original = explorer.goalPosition
  let first = try #require(original)
  #expect(first != start && first != home)
  for i in 17...37 {
    let held = picture(explorer, i, opposed: true)
    #expect(held.velocity == .zero)
  }
  var moved = false
  for i in 38...50 {
    let wish = picture(explorer, i)
    moved = moved || (wish.phase == .explore && wish.velocity.length > 0)
  }
  #expect(moved)
  let replacement = explorer.goalPosition
  let next = try #require(replacement)
  #expect(next != home && (next - first).length > Routes.spacing)
  let json = try JSONSerialization.jsonObject(with: explorer.saved()) as? [String: Any]
  #expect((json?["visited"] as? [Any])?.count == 1)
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

@Test func failedSideStepStillAllowsTheStationTurn() async throws {
  try await stationaryTurn(DroneExplorer())
}

private func stationaryTurn(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  for i in 0...24 { _ = picture(explorer, i, opposed: true, stationary: true) }
  let request = picture(explorer, 25, stationary: true)
  let goal = explorer.goalPosition
  #expect(goal == start)
  #expect(request.phase == .turn && request.velocity == .zero && request.turn > 0)
}

@Test func twoSecondsOfBlockedGuardDecisionsDropTheStation() async throws {
  try await blockedStation(DroneExplorer())
}

private func blockedStation(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  for i in 0...42 {
    let time = Double(i) / 10
    _ = picture(explorer, i, stationary: true)
    explorer.observeGuard(i == 19 ? .explorer : .blocked, at: time, windAllowance: 0.45)
    explorer.observeGuard(.explorer, at: time, windAllowance: 0.45)
    if i == 39 {
      let goal = explorer.goalPosition
      #expect(goal == start)
    }
  }
  let goal = explorer.goalPosition
  let next = try #require(goal)
  #expect(next != home && (next - start).length > Routes.spacing)
  let json = try JSONSerialization.jsonObject(with: explorer.saved()) as? [String: Any]
  #expect((json?["visited"] as? [Any])?.count == 0)
}
