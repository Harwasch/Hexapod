import DroneKit
import DroneSimulated
import Testing

@testable import ScanSim

@Test func stereoUsesTransverseMotionAndNeverSky() {
  #expect(Stereo.lower(24, baseline: 1.5, focal: 2112) > 20)
  #expect(Stereo.lower(24, baseline: 0.01, focal: 2112) == 0)
  #expect(Stereo.lower(24, baseline: .nan, focal: 2112) == 0)
  #expect(Stereo.lower(.nan, baseline: 2, focal: 2112) == 0)
  let world = SimulatedWorld(site: .property)
  var model = Stereo()
  for x in [0.0, 1, 2] {
    let camera = SimulatedWorld.pose(at: P(x, 2, 0), yaw: 0, pitch: 1.55)
    let view = model.sample(world, truth: camera, estimate: camera, bound: 0.06, time: x)
    #expect(view.clearRanges?.metres.allSatisfy { $0 == 0 } == true)
  }
}

@Test func footprintPreservesFullAreaAndAccountsForIncidence() {
  let f = Footprint(SimulatedWorld(site: .factory))
  #expect(f.area == 7260)
  #expect(f.coarse == 0 && f.close == 0)
  let up = P(0, 1, 0)
  let overhead = Footprint.gsd(ray: up * 10, normal: up, focal: 2112)
  #expect(overhead < 0.01 && overhead > 0.0025)
  #expect(Footprint.gsd(ray: P(12, 10, 0), normal: up, focal: 2112) > 0.01)
  #expect(Footprint.gsd(ray: -up, normal: up, focal: 2112) == .infinity)
}

@Test func seedMappingDoesNotRestartAtShardBoundaries() {
  #expect(Summary.world(outdoor: true, seed: 1) == 8)
  #expect(Summary.world(outdoor: true, seed: 98) == 9)
  #expect(Summary.world(outdoor: true, seed: 100) == 11)
  #expect(Summary.world(outdoor: false, seed: 200) == 7)
}

@Test func landingDepthNeedsCurrentStereoAndFreshness() {
  let world = SimulatedWorld(home: 0, seed: 9)
  let p = P(0, 1.67, 0)
  let pose = SimulatedWorld.pose(at: p, yaw: 0, pitch: -1.48)
  var model = Stereo()
  let empty = model.sample(world, truth: pose, estimate: pose, bound: 0.06, time: 0)
  #expect(empty.metres.allSatisfy { $0 == 0 })
  var scan = world.spinScan(rgb: false)
  model.sweep(world, scan: &scan)
  let paired = model.sample(world, truth: pose, estimate: pose, bound: 0.06, time: 1)
  #expect(paired.metres.filter { $0 > 0 }.count > 1000)
  let glare = model.sample(world, truth: pose, estimate: pose, bound: 0.06, time: 2, glare: true)
  #expect(glare.metres.allSatisfy { $0 == 0 })
  var audit = Breakdown()
  #expect(audit.forced)
  audit.landingReason = "explorer"
  #expect(audit.forced)
  audit.shaftAge = 0.12
  #expect(!audit.forced)
  audit.landingReason = "battery"
  #expect(audit.forced)
}
