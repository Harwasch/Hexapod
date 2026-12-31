import DroneKit
import DroneSimulated
import Foundation
import Testing
@testable import DroneExplore

@Test func approachFacesThePadWithoutTurningDuringTranslation() {
  let p = Point(0, 1.26, 1.1)
  let wish = FlightWish(phase: .goHome, velocity: [0,0,-0.5])
  let yaw = PadView.approach(wish, body: SimulatedWorld.pose(at: p, yaw: 1), home: .zero)
  #expect(yaw.velocity == .zero && yaw.turn < 0 && yaw.gimbalPitch == PadView.pitch)
  let aligned = PadView.approach(wish, body: SimulatedWorld.pose(at: p, yaw: 0), home: .zero)
  #expect(aligned.velocity.z == -0.23 && aligned.turn == 0)
  #expect(abs((aligned.gimbalPitch ?? 0) * 180 / .pi + 50) < 0.01)
}

@Test func approachLevelsOnLostLockThroughExplorer() async throws {
  try await checkApproach(DroneExplorer())
}

private func checkApproach(_ e: isolated DroneExplorer) throws {
  let w = SimulatedWorld()
  try e.begin(scan: w.spinScan(rgb: false), space: w.space, profile: SimulatedWorld.profile,
    resume: nil)
  let p = SimulatedWorld.pose(at: [0, 1.26, 0.5], yaw: 0)
  var pose = PoseEstimate(time: 1, state: .locked, body: p, camera: p,
    velocity: .zero, error: 0.01, confidence: 0.95)
  var t = Telemetry(receivedAt: 1, flight: .flying, motorsOn: true, batteryPercent: 24,
    velocity: .zero, gimbalPitch: -0.6)
  let approach = e.wish(pose: pose, telemetry: t, now: 1)
  #expect(approach.gimbalPitch == PadView.pitch)
  pose.state = .lost
  t.receivedAt = 1.1
  let interrupted = e.wish(pose: pose, telemetry: t, now: 1.1)
  #expect(interrupted.phase == .hover && interrupted.velocity == .zero)
  #expect(interrupted.gimbalPitch == 0)
}
