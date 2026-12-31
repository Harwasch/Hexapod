import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func aisle() -> Volume {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  for x: Int32 in -3...7 {
    for z: Int32 in -7...7 {
      for y: Int32 in 2...14 { map.mark(Key(x, y, z), solid: false) }
    }
  }
  return map
}

@Test func quietStationIsRoundTripAndOnlyWaitsOnce() throws {
  let p = Point(0.08, 1.36, 0.08)
  var map = aisle()
  let box = Point(repeating: 0.28)
  let spot = try #require(AirSurvey.station(from: p, box: box, map: map))
  #expect(spot.x > p.x)
  #expect(map.clear(spot, p, box))
  var air = AirSurvey()
  #expect((air.request(at: p, box: box, map: map, now: 0, measured: false)?.velocity.x ?? 0) > 0)
  for i in 0..<210 {
    let ask = air.request(at: spot, box: box, map: map, now: 1 + Double(i) / 10, measured: false)
    #expect(ask?.phase == .hover && ask?.velocity == Point.zero)
  }
  #expect(air.request(at: spot, box: box, map: map, now: 22, measured: false) == nil)
  #expect(abs(air.seconds - 21) < 0.001)
  #expect(air.request(at: spot, box: box, map: map, now: 25, measured: false) == nil)
  map.mark(Key(p), solid: true)
  #expect(AirSurvey.station(from: p, box: box, map: map) == nil)
  #expect(AirSurvey.station(from: p, box: Point(repeating: .nan), map: map) == nil)
}

@Test func guardMeasurementCanFinishWaitButCannotOpenAir() {
  let p = Point(0.24, 1.36, 0.08)
  let map = aisle()
  var air = AirSurvey()
  for i in 0...200 {
    _ = air.request(
      at: p, box: Point(repeating: 0.28), map: map, now: Double(i) / 10, measured: true)
  }
  #expect(air.finished && abs(air.seconds - 16) < 0.001)
  var stale = AirSurvey()
  _ = stale.request(at: p, box: Point(repeating: 0.28), map: map, now: 0, measured: false)
  #expect(
    stale.request(at: p, box: Point(repeating: 0.28), map: map, now: 25, measured: false) == nil)
}

@Test func airborneMeasurementNeverDelaysCriticalLanding() async throws {
  try await measureAtLaunch(DroneExplorer())
}

private func measureAtLaunch(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  try explorer.begin(
    scan: world.spinScan(rgb: false, extended: true), space: world.space,
    profile: SimulatedWorld.profile, resume: nil)
  let body = SimulatedWorld.pose(at: Point(0, 1.232, 0), yaw: 0)
  for i in 0...50 {
    let now = Double(i) / 10
    let pose = PoseEstimate(
      time: now, state: .locked, body: body, camera: body,
      velocity: .zero, error: 0.02, confidence: 0.9)
    var t = Telemetry(receivedAt: now, flight: .flying, motorsOn: true, batteryPercent: 90)
    t.velocity = .zero
    t.batteryCritical = i == 50
    let request = explorer.wish(pose: pose, telemetry: t, now: now)
    if i == 50 {
      #expect(request.phase == .land)
    } else if i >= 32 {
      #expect(request.phase == .hover)
    }
    explorer.observeGuard(.explorer, at: now + 1, windAllowance: 0)
  }
  #expect(explorer.airHoverSeconds > 1)
}
