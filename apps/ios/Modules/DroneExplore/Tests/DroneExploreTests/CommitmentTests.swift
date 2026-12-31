import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func start(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: world.spinScan(rgb: false), space: world.space, profile: SimulatedWorld.profile,
    resume: nil)
}

private func tick(
  _ explorer: isolated DroneExplorer, at time: Double, confidence: Double, critical: Bool = false
) -> FlightWish {
  let body = SimulatedWorld.pose(at: Point(0, 1.26, 0), yaw: 0)
  let pose = PoseEstimate(
    time: time, state: confidence == 0 ? .lost : .locked, body: body, camera: body, error: 0.02,
    confidence: confidence)
  var t = Telemetry(receivedAt: time, flight: .flying, motorsOn: true, batteryPercent: 90)
  t.batteryCritical = critical
  return explorer.wish(pose: pose, telemetry: t, now: time)
}

// Keep SIMD values out of the Swift 6.2 async frame.
private func station(_ explorer: isolated DroneExplorer) -> [Double]? {
  explorer.goalPosition.map { [$0.x, $0.y, $0.z] }
}

@Test func reissuingMissionKeepsCurrentStation() async throws {
  let explorer = DroneExplorer()
  let proposal = AreaProposal(
    id: "room", name: "Room", source: .spin,
    outline: SimulatedWorld(home: 1, seed: 2).space.outline, error: 0.1)
  let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: 4)
  try await explorer.configure(mission: mission, aircraftCeiling: 4, legalCeiling: 4)
  try await start(explorer)
  _ = await tick(explorer, at: 1, confidence: 0.9)
  let goal = await station(explorer)
  try await explorer.configure(mission: mission, aircraftCeiling: 4, legalCeiling: 4)
  let after = await station(explorer)
  #expect(goal != nil && goal == after)
}

@Test func shortLossHoldsWithoutPointingElsewhereAndCannotMaskCriticalBattery() async throws {
  let explorer = DroneExplorer()
  try await start(explorer)
  _ = await tick(explorer, at: 1, confidence: 0.9)
  for (time, confidence) in [(1.1, 0.7), (1.2, 0), (1.3, 0.9)] {
    let held = await tick(explorer, at: time, confidence: confidence)
    #expect(
      held.phase == .hover && held.velocity == .zero && held.turn == 0 && held.gimbalPitch == nil)
  }
  let emergency = await tick(explorer, at: 1.4, confidence: 0, critical: true)
  #expect(emergency.phase == .land)
}

@Test func switchingNeedsPersistentAdvantageAndMinimumDwell() {
  var view = BearingCommitment()
  func choose(_ c: Double, _ a: Double, _ t: Double) -> Double {
    view.choose(c, advantage: a, at: t)
  }
  #expect(choose(0, 0, 0) == 0)
  for i in 1...11 { #expect(choose(1, 0.3, Double(i) / 10) == 0) }
  #expect(choose(1, 0.24, 1.2) == 0)
  for i in 13...24 { #expect(choose(i.isMultiple(of: 2) ? 1 : -1, 0.4, Double(i) / 10) == 0) }
  #expect(choose(1, 0.4, 4) == 0)
  for i in 41...45 { #expect(choose(1, 0.4, Double(i) / 10) == 0) }
  #expect(choose(1, 0.4, 4.7) == 1)
}

@Test func pitchIsConstantThroughReplansAndStepsStayBelowThreeDegrees() {
  var camera = PassCamera()
  var pitch = 0.0
  func slew(_ pass: CameraPass, _ target: Double, _ time: Double) -> Double? {
    camera.slew(
      pass, pitch: target, measured: pitch, picture: time, now: time + 0.1,
      profile: SimulatedWorld.profile)
  }
  for i in 1...60 {
    let t = Double(i) / 10
    let requested = i.isMultiple(of: 2) ? -0.08 : -1.1
    let next = slew(.strip(.zero), requested, t) ?? 10
    #expect(next <= pitch && pitch - next < 3 * Double.pi / 180)
    #expect(slew(.strip(.zero), requested, t) == nil)
    pitch = next
  }
  #expect(abs(pitch + 1.1) < 1e-6)
  let next = slew(.home, -0.12, 6.1) ?? 10
  #expect(next > pitch && next - pitch < 3 * Double.pi / 180)
  #expect(slew(.pad, .nan, 7) == nil)
  #expect(slew(.pad, -1.48, 6) == nil)
}

@Test func onlyPersistentWeaknessCanRequestACheckedRetreat() {
  var state = Recovery()
  func action(_ strong: Bool, _ t: Double) -> Recovery.Action {
    state.action(strong: strong, picture: t, now: t)
  }
  #expect(action(true, 0) == .resume)
  state.lost(at: 1)
  #expect(action(false, 1.4) == .hold)
  #expect(action(false, 1.5) == .retreat)
  #expect(action(true, 1.6) == .hold)
  #expect(action(true, 1.6) == .hold)
  #expect(action(true, 1.8) == .resume)
  #expect(action(false, 1.9) == .hold)
}

@Test func refusedPitchIsOfferedAgainUntilFeedbackMoves() throws {
  var camera = PassCamera()
  func request(_ measured: Double, _ time: Double) -> Double? {
    camera.slew(
      .pad, pitch: -1.48, measured: measured, picture: time, now: time,
      profile: SimulatedWorld.profile)
  }
  // Telemetry continues to report the same angle when the guard refuses
  // the step. Subtracting two nonzero angles can round the span up.
  let first = try #require(request(-0.596, 1))
  #expect(first < -0.596)
  #expect(request(-0.596, 1.1) == first)
  #expect(request(-0.596, 1.2) == first)
  let next = try #require(request(first, 1.3))
  #expect(next < first && next >= first - 0.035)
}
