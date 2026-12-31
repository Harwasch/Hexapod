import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private let door = Passage(centre: Point(0, 1.36, 0.08), forward: Point(0, 0, -1))

private func opening(halfWidth: Int32 = 6) -> Volume {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  for x: Int32 in -10...10 {
    for z: Int32 in -12...12 {
      for y: Int32 in 1...15 {
        map.mark(Key(x, y, z), solid: z == 0 && (x >= halfWidth || x < -halfWidth))
      }
    }
  }
  return map
}

private func ask(
  _ run: inout DoorTransit, _ map: Volume, _ now: Double, position: Point? = nil,
  yaw: Double = 0, measured: Bool = false, lag: Double = 0
) -> FlightWish {
  let p = position ?? run.near
  let body = SimulatedWorld.pose(at: p, yaw: yaw)
  let pose = PoseEstimate(
    time: now - lag, state: .locked, body: body, camera: body, velocity: .zero,
    error: 0.02, confidence: 0.90, velocityError: 0.02)
  let t = Telemetry(
    receivedAt: now, flight: .flying, motorsOn: true, batteryPercent: 90, velocity: .zero)
  return run.request(
    map: map, pose: pose, telemetry: t, profile: SimulatedWorld.profile, now: now,
    measured: measured)
}

@Test func jambMidpointAndNearSideHoverPrecedeStraightTraverse() throws {
  let map = opening()
  let p = Point(0.15, 1.36, 0.88)
  let found = try #require(Passage.find(from: p, along: door.forward, map: map, structural: true))
  #expect((found.centre - door.centre).length < 0.001)
  var run = DoorTransit(found, at: 0)
  #expect(ask(&run, map, 0, position: p).velocity.x < 0)
  #expect(ask(&run, map, 1, yaw: 0.6).turn < 0)
  for i in 0..<160 {
    #expect(ask(&run, map, 2 + Double(i) / 10, measured: true).phase == .hover)
  }
  let start = ask(&run, map, 18, measured: true)
  #expect(abs(run.seconds - 16) < 0.01)
  #expect(run.constrain(.init(phase: .explore, velocity: -door.forward * 0.02)).phase == .hover)
  #expect(run.constrain(.init(phase: .explore, velocity: Point(0.001, 0, -0.1))).phase == .hover)
  #expect(run.constrain(.init(phase: .explore, velocity: door.forward * 0.1, turn: 0.1)).turn == 0)
  #expect(start.velocity.z < 0 && start.turn == 0 && start.velocity.x == 0)
  #expect(ask(&run, map, 19, position: door.centre).turn == 0)
  #expect(ask(&run, map, 20, position: door.centre + door.forward * 0.62).phase == .hover)
  #expect(run.stage == .complete)
}

@Test func fullGustProofAndFreshPicturesAreMandatoryEvenAfterAMeasurement() {
  let narrow = opening(halfWidth: 3)
  var run = DoorTransit(door, at: 0)
  _ = ask(&run, narrow, 0)
  #expect(ask(&run, narrow, 16, measured: true).velocity == .zero)
  #expect(run.stage == .refused)
  var second = DoorTransit(door, at: 0)
  var map = opening()
  _ = ask(&second, map, 0)
  #expect(ask(&second, map, 21, lag: 0.51).velocity == .zero)
  map.mark(Key(door.centre + door.forward * 0.55), solid: true)
  #expect(ask(&second, map, 21.1).velocity == .zero)
  #expect(second.stage == .refused)
}

@Test func refusalBacksOutOnlyOnAProvedAxisAndDefersAdjacentGoals() {
  var map = opening()
  var run = DoorTransit(door, at: 0)
  _ = ask(&run, map, 0)
  _ = ask(&run, map, 21)
  run.refuse(at: 21.1)
  let back = ask(&run, map, 21.3, position: door.centre)
  #expect(back.velocity.z > 0 && back.turn == 0 && back.velocity.x == 0)
  map.mark(Key(run.near), solid: true)
  #expect(ask(&run, map, 21.4, position: door.centre).velocity == .zero)
  #expect(run.stage == .refused)
  var deferred = DeferredDoors()
  deferred.add(door, at: 22)
  #expect(deferred.blocks(from: run.near, to: door.centre + Point(0.32, 0, -1), at: 24))
  #expect(!deferred.blocks(from: run.near, to: run.near + Point(1, 0, 0), at: 24))
  #expect(!deferred.blocks(from: run.near, to: door.centre + door.forward, at: 112))
}

// Older joined and landing guards have no named draught refusals.
// Their concrete enum cases take precedence when present.
private protocol LegacyReasons {}
extension FlightGuardCore.Reason: LegacyReasons {}
extension LegacyReasons {
  fileprivate static var strongDraught: FlightGuardCore.Reason? { nil }
  fileprivate static var noDraughtStop: FlightGuardCore.Reason? { nil }
}

@Test func aDraughtVetoDefersTheOpeningEvenDuringTheNearSideHover() {
  let wind: FlightGuardCore.Reason? = FlightGuardCore.Reason.strongDraught
  let stop: FlightGuardCore.Reason? = FlightGuardCore.Reason.noDraughtStop
  if let wind { #expect(DoorTransit.refused(wind, requestedMove: false)) }
  if let stop { #expect(DoorTransit.refused(stop, requestedMove: true)) }
  #expect(DoorTransit.refused(.noWayHome, requestedMove: false))
  #expect(DoorTransit.refused(.blocked, requestedMove: true))
  #expect(!DoorTransit.refused(.explorer, requestedMove: true))
  #expect(!DoorTransit.refused(.stale, requestedMove: true))
}

@Test func optionalDoorSamplingReturnsToAxisBeforeMeasuringAndNeedsKnownRoom() throws {
  let policy = try #require(TrackerOverlap(minimumShare: 0.6))
  var run = DoorTransit(door, at: 0, overlap: policy)
  let start = run.near
  let map = opening()
  let field = trackingFixture(at: start)
  func step(_ x: Double, _ time: Double, _ samples: LandmarkField) -> FlightWish {
    let body = SimulatedWorld.pose(at: start + Point(x, 0, 0), yaw: 0)
    let pose = PoseEstimate(time: time, state: .locked, body: body, camera: body, velocity: .zero,
      error: 0.01, confidence: 0.97)
    let t = Telemetry(receivedAt: time, flight: .flying, motorsOn: true, velocity: .zero)
    return run.request(map: map, pose: pose, telemetry: t, profile: SimulatedWorld.profile,
      now: time, measured: false, field: samples)
  }
  #expect(step(0, 0, field).velocity.x > 0)
  #expect(step(0.12, 1, field).velocity.x < 0)
  #expect(step(-0.12, 3, field).velocity.x > 0)
  #expect(step(0, 4, field).phase == .hover)
  #expect(run.stage == .measuring)
  run = DoorTransit(door, at: 0, overlap: policy)
  #expect(step(0, 0, LandmarkField()).velocity == .zero)
  #expect(run.stage == .refused)
}
