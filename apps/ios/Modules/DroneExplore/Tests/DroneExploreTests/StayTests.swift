import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func missingReturnDistinguishesLostAirFromAnObstruction() {
  let world = SimulatedWorld()
  var map = Volume(space: world.space, launch: world.launch.position)
  let p = Point(0.08, 1.2, 0.08)
  let box = Point(repeating: 0.05)
  let home = p + Point(0.64, 0, 0)
  #expect(map.routeFailure(from: p, home: home, box: box) == "current unknown")
  map.mark(Key(p), solid: true)
  #expect(map.routeFailure(from: p, home: home, box: box) == "current solid")
}
