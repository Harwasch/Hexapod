import DroneExplore
import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import Sortie


@Test func signedLatticeTestsAllAxesEdgesAndCorners() {
  let directions = OptionsAudit.neighbours
  #expect(directions.count == 26 && Set(directions).count == 26)
  #expect(directions.allSatisfy { abs($0.norm - 1) < 1e-12 && directions.contains(-$0) })
}

@Test func captureAirAtTheSameVoxels() async throws {
  let site = try Site("home")
  let explorer = DroneExplorer()
  let scan = site.spin()
  try await explorer.begin(
    scan: scan, space: site.world.space, profile: SimulatedWorld.profile, resume: nil)
  let map = await explorer.freeSpace()
  let audit = Audit()
  audit.begin(map)
  var p = scan.launch
  p.position.y += 1
  var estimate = PoseEstimate(
    time: 2, state: .locked, body: p, camera: p, error: 0.02, confidence: 0.9)
  let air = try #require(audit.air(estimate, map))
  #expect(air.open == air.spin && air.open == air.retained && air.open.allSatisfy { $0 > 0 })
  estimate.state = .lost
  #expect(audit.air(estimate, map) == nil)
}
