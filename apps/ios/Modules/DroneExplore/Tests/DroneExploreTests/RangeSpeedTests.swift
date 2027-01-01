import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func spinAndFreshPicturesAloneCannotStartAReturnTranslation() async throws {
  try await blindReturn(DroneExplorer())
}

private func blindReturn(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld()
  try explorer.begin(
    scan: world.spinScan(rgb: false), space: world.space, profile: SimulatedWorld.profile,
    resume: nil)
  let body = SimulatedWorld.pose(at: [0.65, 1.26, 0], yaw: 0)
  let camera = SimulatedWorld.pose(at: body.position, yaw: -.pi / 2)
  var requests = 0
  for i in 0...16 {
    let t = Double(i) / 10
    let fix = PoseEstimate(
      time: t, state: .locked, body: body, camera: camera, velocity: .zero,
      error: 0.02, confidence: 0.9)
    let packet = Telemetry(
      receivedAt: t, flight: .flying, motorsOn: true, batteryPercent: 23,
      height: body.position.y - world.launch.position.y, velocity: .zero)
    let w = explorer.wish(pose: fix, telemetry: packet, now: t)
    if w.phase == .goHome { requests += 1 }
    #expect(w.velocity == .zero)
  }
  #expect(requests > 0)
}

private let centre = Point(0, 1.26, 0)
private let front = Point(0, 0, -1)
private let camera = SimulatedWorld.pose(at: centre, yaw: 0)

private func wall(_ range: Float = 7, time: Double = 1, facing: Pose = camera) -> DepthView {
  var d = DepthView(
    time: time, width: 64, height: 36, metres: Array(repeating: range, count: 64 * 36),
    lens: SimulatedWorld.lens, camera: facing, relativeError: 0.1)
  d.positionBound = 0.09
  return d
}

private func fix(_ time: Double = 1, velocity: Point = .zero) -> PoseEstimate {
  PoseEstimate(
    time: time, state: .locked, body: camera, camera: camera, velocity: velocity,
    error: 0.03, confidence: 0.9, velocityError: 0.08)
}

private func sweep(_ velocity: Point = .zero) throws -> BrakeSweep {
  var profile = SimulatedWorld.profile
  profile.halfExtents = [0.14, 0.06, 0.14]
  let t = Telemetry(
    receivedAt: 1, flight: .flying, motorsOn: true, height: centre.y, velocity: velocity)
  return try #require(BrakeSweep(
    pose: fix(velocity: velocity), telemetry: t, profile: profile, launch: .zero, now: 1.15))
}

@Test func foregroundStopPricesTheWalkerAndTheMeasuredBrake() throws {
  let clear = try sweep()
  let moving = try sweep(front * 0.5)
  let prices = [3.506, 3.805, 4.114, 4.433, 4.762, 5.101, 5.450, 5.809, 6.178, 6.557]
  for (i, price) in prices.enumerated() {
    let speed = Double(i + 1) / 10
    let proof = clear.foregroundStop(axis: front, speed: speed, elapsed: 0.50, origin: centre)
    #expect(abs(proof.distance - price) < 0.00051)
  }
  let slower = moving.foregroundStop(axis: front, speed: 0.1, elapsed: 0.50, origin: centre)
  #expect(abs(slower.distance - 4.762) < 0.00051)
}

@Test func rangeSpeedOnlyUsesWholeBinsThatFitAndKeepsTheDepthClock() throws {
  let brake = try sweep()
  var gate = RangeSpeed()
  gate.submit(wall(5))
  gate.register(fix(), now: 1.15)
  // Effective return 5 * 0.80 - 0.09 = 3.91 m. A picture that
  // refreshes the pose alone cannot refresh the old wall distance.
  #expect(gate.speed(front, sweep: brake, now: 1.15) == 0.3)
  #expect(gate.speed(front * 0.19, sweep: brake, now: 1.15) == 0.1)
  #expect(gate.speed(front * 0.099, sweep: brake, now: 1.15) == 0)
  #expect(gate.speed(-front, sweep: brake, now: 1.15) == 0)
  #expect(gate.speed([1, 0, 0], sweep: brake, now: 1.15) == 0)
  gate.register(fix(1.4), now: 1.4)
  #expect(gate.speed(front, sweep: brake, now: 1.4) == 0.2)
  #expect(gate.speed(front, sweep: brake, now: 1.42) == 0)
  #expect(gate.speed(front, sweep: brake, now: .nan) == 0)
  #expect(gate.speed(front, sweep: brake, now: 0.9) == 0)
}

@Test func noPositiveRangeAcrossTheWholeFootprintMeansNoTranslation() throws {
  let brake = try sweep()
  var gate = RangeSpeed()
  gate.submit(wall())
  gate.register(fix(), now: 1.15)
  #expect(gate.speed(front, sweep: brake, now: 1.15) > 0)
  for invalid: Float in [0, -1, .nan, .infinity, 1.2] {
    var partial = wall(time: 1.1)
    partial.metres[19 * 64 + 34] = invalid
    gate.submit(partial)
    gate.register(fix(1.1), now: 1.15)
    #expect(gate.speed(front, sweep: brake, now: 1.15) == 0)
  }
  gate.submit(wall(time: 1.3))
  gate.register(fix(1.1), now: 1.15)
  #expect(gate.speed(front, sweep: brake, now: 1.35) == 0)
  gate.submit(wall(time: 1.1, facing: SimulatedWorld.pose(at: centre, yaw: 1)))
  gate.register(fix(1.1), now: 1.15)
  #expect(gate.speed(front, sweep: brake, now: 1.15) == 0)
}

// Synthetic unobstructed approach for planner tests. The drone has to
// see the leg it requests, even when the test supplies a frozen body.
func observeLeg(
  _ explorer: isolated DroneExplorer, at point: Point, time: Double, to target: Point? = nil
) -> Pose? {
  guard let end = target ?? explorer.progress().path.first else { return nil }
  let ray = end - point
  guard ray.length > 0.01 else { return nil }
  let optical = SimulatedWorld.pose(
    at: point, yaw: atan2(ray.x, -ray.z), pitch: atan2(ray.y, hypot(ray.x, ray.z)))
  explorer.observe(wall(6, time: time, facing: optical))
  return optical
}

@Test func rangeSpeedNeverRoundsUpOrReusesDepthAfterLoss() throws {
  let brake = try sweep()
  var gate = RangeSpeed()
  gate.submit(wall(9))
  gate.register(fix(), now: 1.15)
  for i in 1...10 {
    let bin = Double(i) / 10
    #expect(gate.speed(front * (bin + 0.049), sweep: brake, now: 1.15) == bin)
  }
  gate.register(PoseEstimate(time: 1.16, state: .lost), now: 1.16)
  gate.register(fix(1.2), now: 1.2)
  #expect(gate.speed(front, sweep: brake, now: 1.2) == 0)
}

@Test func rangeSpeedRejectsInvalidCalibrationAndCaptureError() throws {
  let brake = try sweep()
  var invalid = [DepthView](repeating: wall(), count: 6)
  invalid[0].positionBound = nil
  invalid[1].positionBound = .nan
  invalid[2].relativeError = -.infinity
  invalid[3].lens.fx = .nan
  invalid[4].lens.calibrated = false
  invalid[5].width = .max
  for view in invalid {
    var gate = RangeSpeed()
    gate.submit(view)
    gate.register(fix(), now: 1.15)
    #expect(gate.speed(front, sweep: brake, now: 1.15) == 0)
  }
}
