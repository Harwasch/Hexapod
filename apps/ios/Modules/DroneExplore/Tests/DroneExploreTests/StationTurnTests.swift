import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func takeEverySectorBeforeChangingPitchOrLeaving() {
  for lower in [true, false] {
    var turn = StationTurn()
    var t = 0.0
    let station = Point(1, 1, 1)
    var completed = false
    let passes = lower ? 2 : 1
    for pass in 0..<passes {
      let pitch = pass == 0 ? 0.0 : -0.46
      for i in 0...6 {
        let yaw = wrapped(2.9 + Double(i) * .pi / 3)
        for j in 0..<2 {
          let next = turn.next(
            at: station, yaw: yaw, measured: pitch, picture: t, now: t,
            lens: SimulatedWorld.lens, lower: lower)
          switch next {
          case .look(let wish):
            #expect(wish.velocity == .zero && wish.phase == .turn)
            if i == 6 && j == 1 { #expect(wish.gimbalPitch == -0.46 && pass == 0) }
          case .complete:
            #expect(i == 6 && j == 1 && pass == passes - 1)
            completed = true
          case .interrupted: Issue.record("Uninterrupted scan timed out")
          }
          t += 0.1
        }
      }
    }
    #expect(completed && turn.sector == 6)
  }
}

@Test func heldOrOffPitchPicturesCannotCompleteASector() {
  var turn = StationTurn()
  for i in 0..<50 {
    let t = Double(i) / 10
    let step = turn.next(
      at: .zero, yaw: 0, measured: i <= 1 ? 0 : -0.2,
      picture: i <= 1 ? 0 : t, now: t, lens: SimulatedWorld.lens, lower: true)
    guard case .look(let wish) = step else { Issue.record("Counted a missing bearing"); return }
    #expect(wish.turn == 0 && wish.velocity == .zero && turn.sector == 0)
  }
  let stalled = turn.next(
    at: .zero, yaw: 0, measured: 0, picture: 6, now: 6,
    lens: SimulatedWorld.lens, lower: true)
  guard case .interrupted = stalled else { Issue.record("Unbounded turn"); return }
}

@Test func stationYawIsIndependentOfLateralGuidance() {
  var turn = StationTurn()
  for t in [0.0, 0.1, 0.2] {
    let step = turn.next(
      at: .zero, yaw: 0, measured: 0, picture: t, now: t,
      lens: SimulatedWorld.lens, lower: true)
    guard case .look(let wish) = step else { Issue.record("Charged a false visit"); return }
    #expect(wish.velocity == .zero)
    if t == 0.2 { #expect(wish.turn > 0 && wish.turn <= 0.65) }
  }
  let empty = Survey(volume: Volume(space: SimulatedWorld().space, launch: .zero))
  #expect(!StationTurn.supportsLower(from: .zero, survey: empty, lens: SimulatedWorld.lens))
}

@Test func firstCameraStationPrecedesTheOptionalPadTranslation() async throws {
  try await checkLaunchPictures(DroneExplorer())
}

private func checkLaunchPictures(_ explorer: isolated DroneExplorer) throws {
  let w = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: w.spinScan(rgb: false, extended: true), space: w.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: Point(0, 1.26, 0), yaw: 0)
  var turned = false
  for i in 0...240 {
    let t = Double(i) / 10
    let pose = PoseEstimate(
      time: t, state: .locked, body: body, camera: body, velocity: .zero,
      error: 0.025, confidence: 0.92, velocityError: 0.08)
    let packet = Telemetry(
      receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 94,
      height: 1.20, velocity: .zero, gimbalPitch: 0)
    let wish = explorer.wish(pose: pose, telemetry: packet, now: t)
    if i > 210 {
      #expect(wish.velocity == .zero && (wish.gimbalPitch ?? 0) == 0)
      turned = turned || (wish.phase == .turn && wish.turn > 0)
    }
  }
  #expect(turned)
}
