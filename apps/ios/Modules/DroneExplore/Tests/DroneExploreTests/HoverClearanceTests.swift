import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func hoverForecastUsesEveryDistinctPictureButNeverShrinksTheLiveBox() {
  var history = HoverClearance()
  for i in 1...10 {
    history.sample(i == 1 ? [1, 0.7, 1] : [0.711, 0.61, 0.711], picture: Double(i))
    history.sample([2, 2, 2], picture: Double(i))
  }
  #expect(history.p90 == Point(0.72, 0.61, 0.72))
  history.sample([.nan, 0, 0], picture: 11)
  history.sample([1, 1, 1], picture: 9)
  #expect(history.required(over: [0.2, 0.62, 0.2]) == Point(0.72, 0.62, 0.72))
  history.sample([1.2, 0.7, 1.2], picture: 12)
  #expect(history.p90.x == 1)
  #expect(history.required(over: .zero).x == 1.2)
}

@Test func hoverPaysForHorizontalMomentumAndHeightMismatch() throws {
  let body = SimulatedWorld.pose(at: [0, 1.25, 0], yaw: 0)
  let pose = PoseEstimate(
    time: 1, state: .locked, body: body, velocity: .zero, error: 0.03, confidence: 0.9,
    velocityError: 0.08)
  let packet = Telemetry(
    receivedAt: 1, flight: .flying, height: 1.15, velocity: [0.2, 0, 0])
  let profile = SimulatedWorld.profile
  let sweep = try #require(BrakeSweep(
    pose: pose, telemetry: packet, profile: profile, launch: .zero, now: 1.15))
  let h = profile.halfExtents
  let stop = 0.2 * 0.5 + 0.04 / 2.4
  let margin = pose.sweepBound(age: 0.15, speed: 0.2, braking: 1.2, wind: profile.wind)
  #expect(abs(sweep.hoverBox.x - hypot(h.x, h.z) - 0.08 - margin - stop) < 1e-9)
  #expect(abs(sweep.hoverBox.y - h.y - 0.181 - margin - stop) < 1e-9)
}

@Test func growingBoxRetreatsBeforeClosureOnlyAlongRecheckedAir() throws {
  let w = SimulatedWorld()
  var map = Volume(space: w.space, launch: w.launch.position)
  for x: Int32 in -7...7 {
    for z: Int32 in -7...7 {
      for y: Int32 in 2...13 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  let centre = Point(0, 1.25, 0)
  let narrow = Point(0.74, 1.25, 0)
  var memory = HoverClearance()
  memory.sample(Point(repeating: 0.43), picture: 1)
  memory.remember(centre, in: map)
  #expect(memory.retreat(from: narrow, toward: centre, in: map, now: 1) == nil)
  memory.sample(Point(repeating: 0.49), picture: 1.1)
  var obstructed = memory
  #expect(memory.retreat(from: narrow, toward: centre, in: map, now: 1.1) == centre)
  #expect(memory.retreat(from: narrow, toward: centre, in: map, now: 1.2) == nil)
  map.mark(Key(centre), solid: true)
  #expect(obstructed.retreat(from: narrow, toward: centre, in: map, now: 1.1) == nil)
}

@Test func aHoverAtRestStillPaysForTheGuardsMillimetreProbe() throws {
  let pose = PoseEstimate(
    time: 1, state: .locked, body: SimulatedWorld.pose(at: [0, 1.25, 0], yaw: 0),
    velocity: .zero, error: 0.03, confidence: 0.9, velocityError: 0.08)
  let packet = Telemetry(receivedAt: 1, flight: .flying, height: 1.25, velocity: .zero)
  let profile = SimulatedWorld.profile
  let sweep = try #require(BrakeSweep(
    pose: pose, telemetry: packet, profile: profile, launch: .zero, now: 1.15))
  let speed = sqrt(0.36 + 2.4 * 0.001) - 0.6
  let h = profile.halfExtents
  let margin = pose.sweepBound(age: 0.15, speed: speed, braking: 1.2, wind: profile.wind)
  #expect(abs(sweep.hoverBox.x - hypot(h.x, h.z) - 0.08 - margin) < 1e-9)
  #expect(abs(sweep.hoverBox.y - h.y - 0.081 - margin) < 1e-9)
}
