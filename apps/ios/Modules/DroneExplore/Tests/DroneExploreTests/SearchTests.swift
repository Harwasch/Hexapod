import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func aSingleEmptySearchIsNotCompletion() {
  var search = StationSearch()
  #expect(!search.widened)
  #expect(!search.missed(at: 7))
  #expect(!search.ready(at: 8))
  #expect(!search.ready(at: .nan))
  #expect(search.ready(at: 10))
  #expect(search.widened)
  #expect(!search.missed(at: 37))  // Time without pictures does not buy retries.
  for i in 1...5 { #expect(!search.missed(at: 37 + Double(i * 3))) }
  #expect(search.missed(at: 55))
}

@Test func fullBatteryNeverLatchesLandOnStationStallsOrWeakPictures() async throws {
  let explorer = DroneExplorer()
  let world = SimulatedWorld(home: 1, seed: 6)
  try await explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: Point(0, 1.26, 0), yaw: 0)
  for i in 0...480 {
    let t = Double(i) / 10
    let pose = PoseEstimate(
      time: t, state: .locked, body: body, camera: body, velocity: .zero,
      error: 0.02, confidence: i > 60 && i < 115 ? 0.68 : 0.92)
    let telemetry = Telemetry(
      receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 91,
      velocity: .zero, gimbalPitch: 0)
    let wish = await explorer.wish(pose: pose, telemetry: telemetry, now: t)
    #expect(wish.phase != .land && wish.phase != .goHome)
  }
  let pending = await explorer.awaitingGuardLanding
  #expect(!pending)
}
