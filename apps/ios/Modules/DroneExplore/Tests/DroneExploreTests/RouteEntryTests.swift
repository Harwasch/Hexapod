import DroneExplore
import DroneKit
import DroneSimulated
import Testing

@Test func losingTheRouteStartsOnlyABoundedSearchThroughPublicExplorer() async throws {
  let explorer = DroneExplorer()
  let world = SimulatedWorld()
  let scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
  try await explorer.begin(scan: scan, space: world.space, profile: SimulatedWorld.profile, resume: nil)
  // A real lock but no proved stop without a scan. Neither fresh pictures
  // nor repeated requests can refresh the single search deadline.
  let body = SimulatedWorld.pose(at: .init(0.35, 1.26, 0), yaw: 0)
  for time in [1.0, 1.1, 8.99, 9, 10] {
    let estimate = PoseEstimate(time: time, state: .locked, body: body, camera: body,
      velocity: .zero, error: 0.01, confidence: 0.95)
    let input = Telemetry(receivedAt: time, flight: .flying, motorsOn: true,
      batteryPercent: 95, velocity: .zero, gimbalPitch: 0)
    let request = await explorer.wish(pose: estimate, telemetry: input, now: time)
    let budget = await explorer.returnBudget()
    #expect(budget == .noKnownWayHome)
    #expect(request.velocity == .zero)
    if time < 9 {
      #expect(request.phase == .turn && request.turn > 0 && request.turn <= 0.28)
    } else {
      #expect(request.phase == .hover && request.turn == 0)
    }
  }
}
