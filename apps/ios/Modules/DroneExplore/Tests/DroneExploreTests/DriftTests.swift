import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

@Test func padDriftNeedsTheWholeRisingShaft() async throws {
  try await checkPad(DroneExplorer())
}

private func checkPad(_ explorer: isolated DroneExplorer) throws {
  let world = SimulatedWorld(home: 1, seed: 2)
  let scan = world.spinScan(rgb: false, extended: true)
  try explorer.begin(scan: scan, space: world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = explorer.freeSpace()
  let p = scan.launch.position
  func travel(_ direction: Point, _ length: Double) -> Double {
    map.freeTravel(from: p, along: direction, halfExtents: Point(0.32, 0.18, 0.32), limit: length)
  }
  #expect(travel([0, 1, 0], 1.2) == 1.2)
  #expect(travel([0.8, 0.6, 0], 0.01) == 0.01)
  #expect(travel([0.8, 0.6, 0], 0.05) == 0)
  #expect(travel([1, 0, 0], 0.01) == 0)
  #expect(travel([-0.8, -0.6, 0], 0.01) == 0)
}
