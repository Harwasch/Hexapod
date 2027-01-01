import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

@testable import Sortie

private func blankScan(_ world: SimulatedWorld) -> SpinScan {
  SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
}

@Test func phoneWalkChecksTheEntireBodyAndFloor() throws {
  var room = SimulatedWorld(home: 1)
  let start = room.launch.position
  let end = start + P(1.4, 0, 0)
  #expect(ScanPerson.walkable(room, from: start, to: end))
  #expect(!ScanPerson.walkable(room, from: start, to: P(3, 0, 0)))
  room.movePerson(to: P(0.7, 0, 0))
  #expect(!ScanPerson.walkable(room, from: start, to: end))
  var person = ScanPerson(policy: .follow, world: room, time: 23)
  var scan = blankScan(room)
  #expect(person.respond(check: .texture, step: .right, world: room, scan: &scan))
  let blocked = try #require(person.events.first)
  #expect(blocked.action == "blocked" && blocked.from == blocked.to)
  #expect(scan.keyframes.isEmpty)
}

@Test func phoneMistakesAreRepeatableAndUseMeasuredFrames() throws {
  let world = try Site("factory", seed: 2).world
  var scan = blankScan(world)
  var person = ScanPerson(policy: .follow, world: world, time: 23)
  for _ in 0..<2 {
    #expect(person.respond(check: .texture, step: .left, world: world, scan: &scan))
  }
  #expect(person.events.map(\.prompt) == ["Step left", "Step left"])
  #expect(person.events.map(\.action) == ["Step left", "Step right"])
  #expect(person.events.allSatisfy { $0.reacted > $0.asked && $0.finished > $0.reacted })
  #expect(scan.keyframes.count == 8 && scan.launch == world.launch)
  var t = 23.0
  for frame in scan.keyframes {
    #expect(frame.picture.time > t && frame.picture.time == frame.depth.time)
    #expect(frame.depth.relativeError == 0.012)
    #expect(frame.depth.positionBound == 0.012 + 0.001 * frame.picture.time)
    t = frame.picture.time
  }
  let end = try #require(person.events.last)
  let camera = SimulatedWorld.pose(at: end.to, yaw: 0)
  let depth = try #require(scan.keyframes.last?.depth)
  #expect(depth.camera == world.phonePose(camera, time: t))
  #expect(depth.metres == world.phoneDepth(camera: camera, time: t).metres)
  #expect(!person.respond(check: .ready, step: nil, world: world, scan: &scan))
  #expect(person.ready && scan.keyframes.count == 8)
}

@Test func phoneNeverMovesThePadOrRunsPastTheDeadline() {
  let world = SimulatedWorld()
  for policy in [ScanPerson.Policy.follow, .ignore] {
    for step in [DroneTracker.SpinStep.left, .relocate] {
      var person = ScanPerson(policy: policy, world: world, time: 59)
      var scan = blankScan(world)
      #expect(!person.respond(check: .texture, step: step, world: world, scan: &scan))
      #expect(person.events.last?.finished == (policy == .follow ? 60 : 59))
      #expect(!person.ready && scan.keyframes.isEmpty && scan.launch == world.launch)
    }
  }
}

@Test func realScanStopsAtReadyAndIgnoreAddsNoViews() async throws {
  let site = try Site("factory", seed: 2)
  let profile = SimulatedWorld.profile
  let (base, ignored) = try await ScanPerson.prepare(
    site, policy: .ignore, tracker: DroneTracker(), profile: profile)
  let (guided, followed) = try await ScanPerson.prepare(
    site, policy: .follow, tracker: DroneTracker(), profile: profile)
  #expect(ignored.events.count == 1 && ignored.events.first?.frames == 0)
  #expect(ignored.events.first?.prompt == followed.events.first?.prompt)
  #expect(base.launch == guided.launch)
  #expect(guided.keyframes.count == base.keyframes.count + followed.events.reduce(0) { $0 + $1.frames })
  #expect(followed.ready || followed.events.last?.finished == 60)
  #expect(followed.events.dropLast().allSatisfy { $0.check != "Ready" })
  if ignored.ready {
    #expect(followed.events.count == 1)
  } else {
    #expect(ignored.events.first?.action == "ignored")
  }
}
