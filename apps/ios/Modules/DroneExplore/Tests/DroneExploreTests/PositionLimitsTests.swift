import DroneKit
import DroneSimulated
import Testing

@testable import DroneExplore

@Test func lockAndConfidenceAloneDoNotAdmitApproachOrTransit() {
  let world = SimulatedWorld(site: .property)
  var map = Volume(space: world.space, launch: world.launch.position)
  let profile = SimulatedWorld.profile
  let p = Point(0, 5, 0)
  let body = SimulatedWorld.pose(at: p, yaw: 0)
  var pose = PoseEstimate(
    time: 1, state: .locked, body: body, camera: body, velocity: .zero,
    error: 0.06, confidence: 1, velocityError: 0.1)
  #expect(pose.forApproach(at: 1))
  #expect(!pose.forApproach(at: 1.2))
  #expect(!pose.forApproach(at: 0.9))
  pose.error = 0.075
  #expect(!pose.forApproach(at: 1))
  #expect(pose.forBearing(at: 1))
  pose.error = 0.08
  #expect(!pose.forBearing(at: 1))
  pose.error = 0.1
  #expect(!pose.forRecovery(at: 1))
  pose.error = 0.18
  #expect(!pose.forApproach(at: 1))
  #expect(!map.allowsTransit(pose, at: 1, profile: profile))
  var grid = SurveyGrid(world.space)
  for x in -10...10 {
    for z in -10...10 {
      grid.columns[SurveyGrid.id(x, z)] = .init(open: .max)
    }
  }
  map.atlas = grid
  #expect(map.allowsTransit(pose, at: 1, profile: profile))
  #expect(!pose.forApproach(at: 1))
  #expect(!map.allowsTransit(pose, at: 1.51, profile: profile))
  map.atlas?.columns[SurveyGrid.id(3, 0)]?.blocked = 1 << 20
  #expect(!map.allowsTransit(pose, at: 1, profile: profile))
  pose.error = .nan
  #expect(!map.allowsTransit(pose, at: 1, profile: profile))
  pose.error = 0.01
  pose.source = .gps
  #expect(!pose.forApproach(at: 1))
}
