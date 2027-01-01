import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated

/// Geometry experiment only. No controller, trajectory, tracking, or
/// admissions. Hold the sketch fixed so the two schedules share the input.
extension RoomTourTests {
  @Test func residualBySurface() throws {
    for n in [3, 4, 7, 8] {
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
      let seed = try #require(planner.plan(sketch, map: map))
      let stations = planner.groups(seed.views) { q in mission.allows(q, halfExtents: planner.hull)
      }
      let bands = stations.enumerated().flatMap { index, v in
        v.sweep(start: 0, pitch: index % 2 == 0 ? -0.43 : 0.43)
      }
      var original = Surface(world)
      for key in original.buckets.keys { original.buckets[key]?.removeAll { $0.centre.z < z } }
      original.area = original.remaining.reduce(0) { $0 + $1.area }
      for mode in 1...2 {
        var surface = original
        var earlier = [RoomView]()
        var cameras = [P]()
        func expose(_ views: [RoomView]) {
          for view in views {
            let c = SimulatedWorld.pose(at: view.position, yaw: view.yaw, pitch: view.pitch)
            surface.observe(Exposure(time: 0, body: c, camera: c, velocity: .zero, world: world))
            cameras.append(view.position)
          }
        }
        if mode == 1 {
          expose(bands)
          earlier = planner.plan(sketch, map: map, coveredBy: bands)?.views ?? seed.views
        } else {
          earlier = RoomPass.walls(home: planner.home)
        }
        expose(earlier)
        let first = surface.coverage
        var stop = "loop-limit"
        for _ in 0..<8 {
          guard let next = planner.plan(sketch, map: map, detailAfter: earlier) else {
            stop = "no-route"
            break
          }
          if next.views.isEmpty {
            stop = "no-detail"
            break
          }
          earlier += next.views
          expose(next.views)
        }
        // Mark the part of the residual hidden by non-shell objects
        // from at least one otherwise eligible position (irrespective of framing).
        let furniture = world.boxes.dropFirst().filter {
          $0.low.y > 0 && $0.high.y < world.space.ceiling || $0.high.y < 1.75
        }
        var left = [String: Double]()
        var blocked = 0.0
        var once = 0.0
        for patch in surface.remaining {
          let c = patch.centre
          let kind: String
          if abs(c.y) < 0.001 {
            kind = "floor"
          } else if abs(c.y - world.space.ceiling) < 0.001 {
            kind = "ceiling"
          } else if let door = world.doorway, abs(c.z - door.z) < 0.2, abs(c.x - door.x) < 0.85 {
            kind = "doorway"
          } else if world.boxes.contains(where: {
            $0.low.y == 0 && $0.high.y >= 1.75 && $0.distance(from: c) < 0.001
          }) {
            kind = "wall"
          } else {
            kind = "objects"
          }
          left[kind, default: 0] += patch.area
          if patch.first != nil { once += patch.area }
          if cameras.contains(where: { v in
            patch.visible(v, []) != nil && patch.visible(v, Array(furniture)) == nil
          }) {
            blocked += patch.area
          }
        }
        print(
          "RESIDUAL", n, mode, cameras.count, stop, 100 * first, 100 * surface.coverage,
          original.area, left["wall", default: 0], left["ceiling", default: 0],
          left["floor", default: 0], left["objects", default: 0], left["doorway", default: 0], once,
          blocked)
        #expect(abs(surface.seen + left.values.reduce(0, +) - original.area) < 1e-6)
      }
    }
  }
}
