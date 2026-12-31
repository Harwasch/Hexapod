import CTracking
import DroneKit
import Foundation
import Testing

@testable import DroneTrack

private func calibration() throws -> MotionNoise {
  try #require(
    MotionNoise(speed: 0.03, bias: 0.003, scale: 0.02, height: 0.04, heading: 0.01, yawWalk: 0.001))
}

private func packet(_ time: Double) -> Telemetry {
  Telemetry(
    receivedAt: time, flight: .flying, height: 1.3, velocity: XYZ(0, 0, -0.4),
    attitude: XYZ(0, 0.7, 0), gimbalPitch: 0)
}

private func start(_ n: MotionNoise) throws -> Navigation {
  var filter = Navigation()
  let valid = filter.advance(packet(0), at: 0, launch: 0, noise: n)
  #expect(valid)
  let pose = PoseEstimate(time: 0, state: .locked, body: Room.pose(), error: 0.03, confidence: 0.9)
  let anchored = filter.observe(pose, launch: 0, fixed: true, noise: n)
  #expect(anchored)
  filter.fix(
    SpinPosition(position: Room.pose().position, horizontalError: 1, verticalError: 2), time: 0,
    noise: n)
  return filter
}

@Test func noFreshStampFromPrediction() throws {
  let n = try calibration()
  var filter = try start(n)
  for i in 1...6 {
    let t = Double(i) / 10
    let ok = filter.advance(packet(t), at: t, launch: 0, noise: n)
    #expect(ok)
    let estimate = filter.coast(DTField(), noise: n)
    if i == 6 {
      #expect(estimate == nil)
    } else {
      let p = try #require(estimate)
      #expect(p.source == .gps && p.camera == nil && p.time == 0)
      #expect(p.positionBound(age: t) > p.positionBound(age: 0))
      #expect(p.motionLimit(age: t, clearance: 0.05, travel: 1, braking: 1.2, cap: 1, wind: 0) == 0)
    }
  }
}

@Test func persistentJumpNeverMovesTheOrigin() throws {
  let n = try calibration()
  var filter = try start(n)
  var previousError = 0.0
  for i in 1...100 {
    let t = Double(i) / 10
    let ok = filter.advance(packet(t), at: t, launch: 0, noise: n)
    #expect(ok)
    let shifted = XYZ(12, 1.3, -8 - 0.4 * t)
    filter.fix(
      SpinPosition(position: shifted, horizontalError: 1, verticalError: 2), time: t, noise: n)
    let value = filter.coast(DTField(), noise: n)
    let pose = try #require(value)
    let p = try #require(pose.body).position
    #expect(abs(p.x) < 0.02 && abs(p.z + 0.4 * t) < 0.05)
    #expect(pose.source == .gps && pose.error >= previousError)
    previousError = pose.error
  }
}

@Test func invalidMotionBreaksCoasting() throws {
  #expect(
    MotionNoise(speed: 0, bias: 0.001, scale: 0.01, height: 0.1, heading: 0.01, yawWalk: .nan)
      == nil)
  let n = try calibration()
  for i in 0...7 {
    var filter = try start(n)
    var bad = packet(0.1)
    switch i {
    case 0: bad.height = .infinity
    case 1: bad.velocity = XYZ(2.9, 0, 0)
    case 2: bad.attitude = XYZ(0, 2, 0)
    case 3: bad.gimbalPitch = .nan
    case 4: bad.receivedAt = 0
    case 5: bad.receivedAt = 0.101
    case 6: bad.gimbalPitch = 1.4
    default: bad.height = 4
    }
    let valid = filter.advance(bad, at: 0.1, launch: 0, noise: n)
    #expect(!valid)
    #expect(filter.camera(offset: .zero) == nil)
  }
}

@Test func relativeMotionNeedsAnAbsoluteStart() throws {
  let n = try calibration()
  var filter = Navigation()
  var flow = DTField()
  flow.valid = 1
  flow.distant = 30
  flow.angularError = 0.01
  for i in 0...3 {
    let t = Double(i) / 10
    let advanced = filter.advance(packet(t), at: t, launch: 0, noise: n)
    #expect(advanced)
    filter.fix(
      SpinPosition(position: Room.pose().position, horizontalError: 1, verticalError: 2), time: t,
      noise: n)
    let prediction = filter.coast(flow, noise: n)
    #expect(prediction == nil)
  }
  filter = try start(n)
  for i in 1...20 {
    let t = Double(i) / 10
    let advanced = filter.advance(packet(t), at: t, launch: 0, noise: n)
    #expect(advanced)
    let prediction = filter.coast(flow, noise: n)
    let pose = try #require(prediction)
    #expect(pose.source == .gps && pose.time == t && filter.evidence == .coast)
    #expect(pose.error > n.bias * t && pose.error > n.scale * 0.4 * t)
  }
}

@Test func commonErrorsSurviveHundredsOfPackets() throws {
  let n = try calibration()
  var filter = try start(n)
  var previous = 0.0
  for i in 1...600 {
    let t = Double(i) / 10
    // A common speed gain, sideways bias and slow heading drift.
    // None of the three average down as independent packet noise.
    var sample = packet(t)
    sample.velocity = XYZ(n.bias, 0, -0.4 * (1 + n.scale))
    sample.attitude = XYZ(0, 0.7 + n.heading + n.yawWalk * sqrt(t), 0)
    sample.height = 1.3 + n.height * sin(t)
    let advanced = filter.advance(sample, at: t, launch: 0, noise: n)
    #expect(advanced)
    var relative = DTField()
    relative.valid = 1
    let result = filter.coast(relative, noise: n)
    let estimate = try #require(result)
    let p = try #require(estimate.body).position
    let actual = distance(p - XYZ(0, 1.3, -0.4 * t))
    #expect(estimate.source == .gps && estimate.error > previous)
    #expect(actual < estimate.positionBound(age: 0))
    if i == 600 { #expect(actual > 0.5 && estimate.error > 0.5) }
    previous = estimate.error
  }
}

@Test func frozenJumpCannotRenewMotion() throws {
  let n = try calibration()
  var filter = try start(n)
  for i in 1...12 {
    let t = Double(i) / 10
    let advanced = filter.advance(packet(t), at: t, launch: 0, noise: n)
    #expect(advanced)
    filter.fix(
      SpinPosition(position: XYZ(12, 1.3, -8), horizontalError: 1, verticalError: 2),
      time: t, noise: n)
    let prediction = filter.coast(DTField(), noise: n)
    if i > 5 { #expect(prediction == nil) }
  }
}

@Test func localResectionPreservesGlobalUncertainty() throws {
  let n = try calibration()
  var filter = try start(n)
  let ok = filter.advance(packet(0.1), at: 0.1, launch: 0, noise: n)
  #expect(ok)
  var observation = DTField()
  observation.valid = 1
  observation.matches = 120
  observation.landmarks = 90
  observation.cells = 8
  let coast = filter.coast(observation, noise: n)
  let prior = try #require(coast)
  let p = try #require(prior.body).position
  observation.resection.p = DTVec(x: p.x + 0.01, y: p.y, z: p.z - 0.09)
  observation.resection.w = 1
  let arm = XYZ(0, 0, -0.09)
  // A dense depth image and lots of good bearings alone cannot lock.
  #expect(filter.resection(observation, prior: prior, offset: arm) == nil)
  observation.inliers = 65
  let measured = try #require(filter.resection(observation, prior: prior, offset: arm))
  #expect(measured.source == .camera && measured.usableLock)
  #expect(measured.positionBound(age: 0) >= prior.positionBound(age: 0))
  let body = try #require(measured.body)
  #expect(abs(body.position.x - p.x - 0.01) < 1e-8)
  #expect(abs(body.position.z - p.z) < 1e-8)
  for i in 0..<6 {
    var bad = observation
    switch i {
    case 0: bad.inliers = 23
    case 1: bad.cells = 4
    case 2: bad.rms = .nan
    case 3: bad.resection.p.x += 1
    case 4: bad.resection.p.y = .infinity
    default: bad.resection.w = 0
    }
    #expect(filter.resection(bad, prior: prior, offset: arm) == nil)
  }
}
