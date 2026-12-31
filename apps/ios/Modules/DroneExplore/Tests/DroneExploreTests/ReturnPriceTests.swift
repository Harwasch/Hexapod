import DroneKit
import DroneSimulated
import Testing
@testable import DroneExplore

@Test func priceIncludesGuardReactionBrakingAndEachTurn() throws {
  let w = SimulatedWorld()
  let body = SimulatedWorld.pose(at: .init(0, 1.26, 0), yaw: 0)
  let pose = PoseEstimate(time: 1, state: .locked, body: body, error: 0.01, confidence: 0.8)
  let map = Volume(space: w.space, launch: w.launch.position)
  let profile = SimulatedWorld.profile
  let nodes = [body.position, Point(2.2, 1.26, 0), Point(2.2, 1.26, 2.2)]
  let quote = try #require(FlightBudget.price(path: nodes, pose: pose, age: 0.2, map: map,
    profile: profile, landing: 12))
  let speed = 0.22 * 0.8
  let brake = try #require(profile.fullStick?.braking)
  #expect(quote.time == pose.time && quote.points == Array(nodes.dropFirst()))
  #expect(abs(quote.travelSeconds - 2 * (2.2 / speed + 2 + 0.55 + speed / brake)) < 1e-8)
  #expect(quote.total == quote.travelSeconds + 20)
  for age in [Double.nan, -1, 0.51] {
    #expect(FlightBudget.price(path: nodes, pose: pose, age: age, map: map,
      profile: profile, landing: 20) == nil)
  }
}

@Test func wideCountdownUsesTheSamePriceWhenSurveyPaceIsHigh() throws {
  let w = SimulatedWorld(site: .property)
  let proposal = AreaProposal(id: "test", name: "Test", source: .plan,
    outline: w.space.outline, error: 0.1)
  let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 1))
  let mission = Mission(scan: [area], mayFly: [area], detail: .overview, heightLimit: 12)
  let body = SimulatedWorld.pose(at: Point(2.2, 1.26, 0), yaw: 0)
  let pose = PoseEstimate(time: 1, state: .locked, body: body, error: 0.01, confidence: 1)
  var pass = WidePass(mission: mission, home: [0, 1.26, 0], ceiling: 12)
  pass.length = 50
  pass.lanes = [Flat(5, 1)]
  let map = Volume(space: w.space, launch: w.launch.position)
  _ = pass.wish(map: map, profile: SimulatedWorld.profile, body: body, pose: pose,
    remaining: 60, now: 1.1)
  #expect(pass.countdown > 32 && pass.countdown == pass.quote?.total)
  #expect(pass.returning)
}

@Test func returnQuoteIsForThisExposureAndDoesNotSurviveLoss() async throws {
  try await checkRouteClock(DroneExplorer())
}

private func checkRouteClock(_ e: isolated DroneExplorer) throws {
  let w = SimulatedWorld()
  try e.begin(scan: w.spinScan(rgb: false), space: w.space, profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: Point(0.5, 1.26, 0), yaw: 0)
  let t = Telemetry(receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 24)
  var pose = PoseEstimate(time: 1, state: .locked, body: body, error: 0.01, confidence: 1)
  _ = e.wish(pose: pose, telemetry: t, now: 1)
  let current = e.homeRoute
  let route = try #require(current)
  #expect(e.currentReturnBudget == .seconds(route.total))
  let timestamp = route.make { stamp, _, _, _ in stamp }
  #expect(timestamp == pose.time)
  pose.state = .lost
  _ = e.wish(pose: pose, telemetry: t, now: 1.1)
  #expect(e.homeRoute == nil)
}
