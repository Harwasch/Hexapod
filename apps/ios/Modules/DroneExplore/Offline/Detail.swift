import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated

/// Geometry experiment only. No controller, trajectory, tracking, or
/// admissions. Hold the sketch fixed so the two schedules share the input.
extension RoomTourTests {
  @Test func angleIndexMatchesOriginal() {
    let index = DirectionIndex()
    var literal = [P]()
    for n in 0..<6000 {
      let a = Double(n % 80) / 300.0
      let r = P(cos(a), sin(a), 0)
      let q =
        n.isMultiple(of: 3) ? -r : n.isMultiple(of: 5) ? P(cos(.pi / 12), sin(.pi / 12), 0) : r
      let original = literal.contains { ($0 * q).sum() <= LegalViews.cosine }
      #expect(index.paired(q, LegalViews.cosine) == original)
      index.append(r)
      literal.append(r)
    }
  }
  @Test func detailBySurface() throws {
    let only = ProcessInfo.processInfo.environment["DRONE_PROJECT_HOME"].flatMap(Int.init)
    for n in 1...8 where only == nil || n == only {
      let world = SimulatedWorld(home: n % 8, seed: UInt64(n))
      let z = world.doorway?.z ?? world.space.outline[0].y
      let outline = world.space.outline.map { [$0.x, max($0.y, z)] as SIMD2<Double> }
      let proposal = AreaProposal(
        id: "room", name: "Room", source: .drawn, outline: outline, error: 0.1)
      let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 1))
      let mission = Mission(scan: [area], mayFly: [area], heightLimit: world.space.ceiling)
      let planner = try #require(
        RoomTour(
          mission: mission, profile: SimulatedWorld.profile, launch: world.launch.position,
          roof: true))
      let scan = world.spinScan(rgb: false, extended: true)
      var sketch = RoomSketch()
      var survey = Survey(volume: Volume(space: world.space, launch: scan.launch.position))
      for frame in scan.keyframes {
        survey.observe(frame.depth, spin: true)
        sketch.observe(frame.depth)
      }
      try survey.volume.mesh(scan)
      let map = survey.volume
      print("MASK", n)
      let judge = try ReachScore(world, mission: mission)
      for mode in 2...3 {
        var cameras = RoomPass.walls(home: planner.home)
        var seconds = 0.0
        var previous = 0.0
        for index in 0...10 {
          let poses = cameras.map {
            SimulatedWorld.pose(at: $0.position, yaw: $0.yaw, pitch: $0.pitch)
          }
          let score = judge.score(poses, ceiling: nil).room
          let area = try #require(score.surface.score)
          #expect(area + 1e-8 >= previous)
          previous = area
          print(
            "DETAIL", n, mode, index, cameras.count, seconds, 100 * area,
            100 * (score.close.score ?? 0))
          let next = try #require(
            planner.plan(sketch, map: map, detailAfter: cameras, surfaceDetail: mode == 3))
          if next.views.isEmpty || seconds + next.seconds > 440 { break }
          seconds += next.seconds
          cameras += next.views
        }
      }
    }
  }
}
