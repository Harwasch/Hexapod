import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func missingReturnDistinguishesLostAirFromAnObstruction() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let p = Point(0.08, 1.2, 0.08)
  let box = Point(repeating: 0.05)
  let home = p + Point(0.64, 0, 0)
  #expect(map.routeFailure(from: p, home: home, box: box) == "current unknown")
  map.mark(Key(p), solid: true)
  #expect(map.routeFailure(from: p, home: home, box: box) == "current solid")
}

private let station = Point(0.35, 1.26, 0)

private func start(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
}

private func tick(
  _ explorer: isolated DroneExplorer, _ now: Double, camera: Bool = true, battery: Double = 94,
  confidence: Double = 0.9, land: Bool = false, range: Bool = false
) -> FlightWish {
  let body = SimulatedWorld.pose(at: station, yaw: 0)
  let optical = range ? observeLeg(explorer, at: station, time: now) : nil
  let fix = PoseEstimate(
    time: now, state: .locked, body: body, camera: camera ? (optical ?? body) : nil, velocity: .zero,
    error: 0.02, confidence: confidence)
  let telemetry = Telemetry(
    receivedAt: now, flight: .flying, motorsOn: true, batteryPercent: battery,
    height: 1.2, velocity: .zero, gimbalPitch: 0, landingDemanded: land)
  return explorer.wish(pose: fix, telemetry: telemetry, now: now)
}

private func stalledReturn(_ explorer: isolated DroneExplorer) throws {
  try start(explorer)
  // No angular progress at the initial view, then no translation on
  // the way back. No optical bearing to support an opportunistic look.
  for i in 0...22 {
    let wish = tick(explorer, Double(i), camera: false)
    if i == 12 { #expect(wish.phase == .goHome) }
  }
}

@Test func stalledReturnCanWithdrawOnlyForAFreshUsefulView() async throws {
  try await withdraw(DroneExplorer())
}

private func withdraw(_ explorer: isolated DroneExplorer) throws {
  try stalledReturn(explorer)
  let uncertain = tick(explorer, 22.5, confidence: 0.68)
  #expect(uncertain.velocity == .zero && uncertain.phase != .explore)
  var moved = false
  for i in 1...35 {
    let w = tick(explorer, 22.5 + Double(i) / 10, range: true)
    moved = moved || (w.phase == .explore && w.velocity.length > 0)
  }
  #expect(moved)
  let goal = explorer.goalPosition
  let next = try #require(goal)
  #expect((next - station).length > 0.32)
  #expect((next - Point(0, 1.26, 0)).length > 0.12)
  let json = try JSONSerialization.jsonObject(with: explorer.saved()) as? [String: Any]
  #expect((json?["visited"] as? [Any])?.count == 0)
}

@Test func stalledReturnCannotUndoLandingOrdersOrUseReserve() async throws {
  try await mandatoryReturn(DroneExplorer())
}

private func mandatoryReturn(_ explorer: isolated DroneExplorer) throws {
  for reason: FlightGuardCore.Reason in [.stopped, .operatorLand, .aircraft, .battery] {
    try stalledReturn(explorer)
    explorer.observeGuard(reason, at: 22, windAllowance: 0.45)
    for i in 0...5 {
      let next = tick(explorer, 22.5 + Double(i))
      #expect(next.phase == .land || next.phase == .hover)
    }
  }
  try stalledReturn(explorer)
  _ = tick(explorer, 22.5, land: true)
  let final = tick(explorer, 23)
  #expect(final.phase == .land)
  try stalledReturn(explorer)
  let low = tick(explorer, 22.5, battery: 24)
  #expect(low.phase == .land)
  let recovered = tick(explorer, 23)
  #expect(recovered.phase == .land)
}

@Test func briefApproachDoubtHoldsTheViewUntilStablePicturesReturn() async throws {
  try await approachDoubt(DroneExplorer())
}

private func approachDoubt(_ explorer: isolated DroneExplorer) throws {
  try start(explorer)
  _ = tick(explorer, 0, camera: false)
  for i in 1...35 {
    let w = tick(explorer, Double(i) / 10, confidence: 0.74)
    if i >= 23 {
      #expect(w.phase == .hover && w.velocity == .zero && w.turn == 0)
    }
  }
  let retained = explorer.goalPosition
  #expect(retained == station)
  let first = tick(explorer, 3.6)
  #expect(first.phase == .hover)
  for i in 37...42 { _ = tick(explorer, Double(i) / 10) }
  let resumed = explorer.goalPosition
  #expect(resumed == station)
}

@Test func lastingApproachDoubtStillEndsTheSurvey() async throws {
  try await lastingDoubt(DroneExplorer())
}

private func lastingDoubt(_ explorer: isolated DroneExplorer) throws {
  try start(explorer)
  _ = tick(explorer, 0, camera: false)
  for i in 1...70 { _ = tick(explorer, Double(i) / 10, confidence: 0.74) }
  let goal = explorer.goalPosition
  #expect(goal != station)
}

@Test func waitingForLandingNeverRequestsAnotherViewAcrossLossAndRelock() async throws {
  try await waitForLanding(DroneExplorer())
}

private func waitForLanding(_ explorer: isolated DroneExplorer) throws {
  try stalledReturn(explorer)
  let request = tick(explorer, 22.5, battery: 24)
  #expect(request == FlightWish(phase: .land))
  let waiting = explorer.awaitingGuardLanding
  #expect(waiting)
  // Keep the landing intent visible for the full answer delay. A brief
  // loss, the guard's own pad look and a fresh fix must not start another
  // inspection, recovery turn, side step or competing gimbal command.
  let body = SimulatedWorld.pose(at: station, yaw: 0)
  for i in 1...90 {
    let now = 22.5 + Double(i) / 20
    let lost = i % 16 == 4
    let pitch = i.isMultiple(of: 2) ? -0.31 : -0.05
    let fix = lost
      ? PoseEstimate(time: now, state: .lost)
      : PoseEstimate(
        time: now, state: .locked, body: body,
        camera: SimulatedWorld.pose(at: station, yaw: 0, pitch: pitch),
        velocity: .zero, error: 0.02, confidence: 0.9)
    let telemetry = Telemetry(
      receivedAt: now, flight: .flying, motorsOn: true, batteryPercent: 24,
      height: 1.2, velocity: .zero, gimbalPitch: pitch)
    let wish = explorer.wish(pose: fix, telemetry: telemetry, now: now)
    #expect(wish == FlightWish(phase: .land))
    explorer.observeGuard(lost ? .stale : .explorer, at: now, windAllowance: 0.45)
  }
}
