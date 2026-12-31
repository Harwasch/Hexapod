import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import Sortie

@Test func touchingIsNotClearance() throws {
  let test = Fixtures.Check(half: P(0.4, 0.3, 0.4), move: 0.5, name: "exact")
  #expect(!Fixtures.fits(test, cm: 80, door: true))
  #expect(Fixtures.threshold(test, door: true) == 81)
  #expect(Fixtures.threshold(test, door: false) == 131)
  #expect(Fixtures.roomScore(test, cm: 130) == 0)
  #expect(Fixtures.roomScore(test, cm: 180) >= 0.90)
  for h in [P(.nan, 0.1, 0.1), P(0.2, 1.12, 0.2), P(0, 0.1, 0.1)] {
    #expect(Fixtures.threshold(.init(half: h, move: 0, name: "bad"), door: true) == nil)
  }
  #expect(throws: DroneFailure.self) { try Fixtures.world("room--1") }
  #expect(throws: DroneFailure.self) { try Fixtures.world("door-200") }
}

@Test func doorwayFloodIncludesOnlyTheLaunchComponent() throws {
  let world = try #require(try Fixtures.world("door-80"))
  let geometry = try MetreGeometry(world, step: 0.2)
  let z = try #require(world.doorway?.z)
  #expect(geometry.poses(0.39).contains { $0.z < z - 1 })
  #expect(!geometry.poses(0.4).contains { $0.z < z - 1 })
  #expect(geometry.poses(3).isEmpty)
  #expect(throws: DroneFailure.self) { try MetreGeometry(world, step: .nan) }
}

@Test func metrePathPreservesTheDoorwayReference() throws {
  let site = try Site("doorway")
  let camera = try MetrePath(site)
  var readings = ScriptClock(site.world)
  for i in 0..<150 {
    let photo = Passage.doorway.sample(site.world, n: i, readings: &readings)
    #expect(camera.position(Double(i) * 0.1) == photo.body.position)
  }
  let ranch = try Site("ranch")
  let outside = try MetrePath(ranch)
  #expect(outside.position(0) == ranch.world.launch.position)
  #expect(outside.rate(9).x > 0)
  #expect(throws: DroneFailure.self) { try MetrePath(Site("home")) }
}
