import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated

/// Geometry experiment only. No controller, trajectory, tracking, or
/// admissions. Hold the sketch fixed so the two schedules share the input.
extension RoomTourTests {
  @Test func closeByBearing() throws {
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
      // Exact horizontal mask. No need to classify wall faces in a test
      // about missing horizontal pairs. Judge coordinates never enter a plan.
      let legal = try LegalViews(world, mission: mission)
      let original = Footprint(world)
      let room = original.buckets.values.joined().filter { $0.p.z >= z }
      let eligible = Set(room.filter { legal.status($0.p, $0.n, gsd: 0.0025) == .paired }.map(\.p))
      var repaired = Set<P>()
      var dropped = Set<P>()
      var old = [P: RoomView]()
      for mode in 2...4 {
        var photos = RoomPass.walls(home: planner.home)
        if mode == 4 {
          var work = RoomSurfaceWork()
          let hints = sketch.patches(in: map)
          var sheet = RoomFinish(targets: planner.shell() + hints, lens: planner.profile.lens)
          sheet.fine = false
          sheet.occupied = Set(hints.map { Key($0.centre / 2) })
          var batch = photos
          while !batch.isEmpty {
            for v in batch {
              sheet.capture(v)
              work.finish(v)
            }
            guard work.advance(witnesses: sheet.witnesses) else { break }
            batch = work.next(
              planner, sketch: sketch, map: map, completed: photos, station: { _ in true })
            photos += batch
          }
        } else {
          for _ in 0..<10 {
            guard let route = planner.plan(
              sketch, map: map, detailAfter: photos, surfaceDetail: mode == 3),
              !route.views.isEmpty
            else { break }
            photos += route.views
          }
        }
        let prefix = photos.count
        if mode == 4 {
          var bank = planner.finish(sketch, map: map, after: photos, station: { _ in true })
          let count = bank.options.count
          while let v = bank.pick(from: photos.last!, station: { _ in true }, reject: { _ in nil })
          {
            photos.append(v)
            let prior = bank.witnesses
            bank.capture(v, expected: v.hits)
            #expect(bank.witnesses > prior)
            #expect(photos.count - prefix <= count)
          }
        }
        var sheet = original
        func missing() -> Set<P> {
          Set(sheet.buckets.values.joined().map(\.p)).intersection(eligible)
        }
        var previous = missing()
        for v in photos {
          let pose = SimulatedWorld.pose(at: v.position, yaw: v.yaw, pitch: v.pitch)
          sheet.observe(Exposure(time: 0, body: pose, camera: pose, velocity: .zero, world: world))
          if mode == 2 {
            let next = missing()
            for key in previous.subtracting(next) { old[key] = v }
            previous = next
          }
        }
        let left = missing()
        let seen = eligible.subtracting(left)
        if mode == 3 { dropped = left.intersection(old.keys) }
        if mode == 4 { repaired = dropped.intersection(seen) }
        print(
          "FINISH", n, mode, room.count, eligible.count, prefix, photos.count, seen.count,
          dropped.count, repaired.count)
        if mode == 4 {
          for pitch in [-1.45, -0.78, 0.0, 0.96] {
            let lost = dropped.filter { old[$0]?.pitch == pitch }
            let raised = lost.filter { (old[$0]?.position.y ?? 0) > planner.home.y + 0.1 }
            print("LOST", n, pitch, lost.count, raised.count, lost.intersection(repaired).count)
          }
          for point in dropped.sorted(by: { ($0.x, $0.z) < ($1.x, $1.z) }) {
            let v = old[point]!
            print("DROPPED", n, point, v.position, v.yaw, v.pitch, repaired.contains(point))
          }
        }
      }
    }
  }
}
