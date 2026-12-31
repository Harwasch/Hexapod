import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func padProjectionChecksAllCornersAtBothHeightBounds() {
  let p = Point(0, 1.5, 0)
  let lens = SimulatedWorld.lens
  let steep = SimulatedWorld.pose(at: p, yaw: 0, pitch: -1.48)
  func fits(_ camera: Pose, _ radius: Double, _ error: Double) -> Bool {
    PadView.contains(camera: camera, lens: lens, centre: .zero, radius: radius, error: error)
  }
  #expect(fits(steep, 0.55, 0.04))
  #expect(!fits(steep, 0.55, 0.30))
  #expect(!fits(steep, 0.65, 0.01))
  #expect(!fits(steep, .nan, 0.01))
  #expect(!fits(SimulatedWorld.pose(at: p, yaw: .pi / 4, pitch: -1.48), 0.55, 0.04))
  #expect(!fits(SimulatedWorld.pose(at: p, yaw: 0, pitch: PadView.pitch), 0.3, 0))
}

@Test func finalRequestSurvivesSlewButIsRevokedBelowHeightOrOnLoss() {
  var look = FinalLook()
  func step(_ t: Double, height: Double, pitch: Double, clear: Bool = true) -> Bool {
    look.ask(at: t, height: height, aligned: true, possible: clear, pitch: pitch)
  }
  #expect(!step(0, height: 1.24, pitch: -0.87))
  #expect(!step(0.1, height: 1.4, pitch: -0.87, clear: false))
  #expect(step(1, height: 1.4, pitch: -0.87))
  #expect(step(1.5, height: 1.4, pitch: -1.48))
  #expect(step(2.0, height: 1.4, pitch: -1.1))
  #expect(step(2.5, height: 1.4, pitch: -0.87))
  #expect(!step(2.6, height: 1.24, pitch: -1.48))
  #expect(!step(2.7, height: 1.4, pitch: -0.87))
  #expect(!step(4, height: .nan, pitch: -0.87))
  look = FinalLook()
  #expect(step(5, height: 1.4, pitch: -0.87))
  #expect(!step(5.51, height: 1.4, pitch: -0.87))
  #expect(!step(5.6, height: 1.4, pitch: -0.87))
}

@Test func lowPadClimbNeedsProvedAirAndNeverLatchesOnTimeout() async throws {
  try await checkLowClimb(DroneExplorer())
}

private func checkLowClimb(_ e: isolated DroneExplorer) throws {
  let w = SimulatedWorld()
  try e.begin(scan: w.spinScan(rgb: false, extended: true), space: w.space,
    profile: SimulatedWorld.profile, resume: nil)
  let p = SimulatedWorld.pose(at: [0, 1.26, 0], yaw: 0)
  let camera = SimulatedWorld.pose(at: p.position, yaw: 0, pitch: PadView.pitch)
  var upward = false
  for i in 0...155 {
    let now = Double(i) * 0.1
    let fix = PoseEstimate(time: now, state: .locked, body: p, camera: camera, velocity: .zero,
      error: 0.01, confidence: 1)
    let t = Telemetry(receivedAt: now, flight: .flying, motorsOn: true, batteryPercent: 25,
      height: 1.2, velocity: .zero, gimbalPitch: PadView.pitch)
    let request = e.wish(pose: fix, telemetry: t, now: now)
    #expect(request.phase != .land && request.velocity.y >= 0 && request.velocity.y <= 0.16)
    upward = upward || request.velocity.y > 0
  }
  #expect(upward)
  let pending = e.awaitingGuardLanding
  #expect(!pending)
}

@Test func publicExplorerHoldsOneRequestUntilLockFailsOrAircraftTakesOver() async throws {
  try await checkFinalSequence(DroneExplorer())
}

private func checkFinalSequence(_ e: isolated DroneExplorer) throws {
  let world = SimulatedWorld()
  try e.begin(scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: [0, 1.45, 0], yaw: 0)
  for i in 0...22 {
    let now = 1 + Double(i) * 0.1
    let pitch = (2...9).contains(i) ? -1.48 : PadView.pitch
    let camera = SimulatedWorld.pose(at: body.position, yaw: 0, pitch: pitch)
    let fix = PoseEstimate(time: now, state: i == 20 ? .lost : .locked,
      body: body, camera: camera, velocity: .zero,
      error: 0.01, confidence: 1, velocityError: 0.01)
    let t = Telemetry(receivedAt: now, flight: .flying, motorsOn: true,
      batteryPercent: 23, height: 1.45 - world.launch.position.y,
      velocity: .zero, gimbalPitch: pitch, landingDemanded: i == 22)
    let request = e.wish(pose: fix, telemetry: t, now: now)
    if i < 20 {
      #expect(request.phase == .land && request.gimbalPitch == PadView.pitch)
    } else if i < 22 {
      #expect(request.phase == .hover && request.velocity == .zero)
      if i == 20 { #expect(request.gimbalPitch == 0) }
    } else {
      #expect(request.phase == .land)
    }
  }
}
