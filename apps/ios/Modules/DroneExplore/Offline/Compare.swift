import DroneKit
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSimulated

// All access to simulator geometry is confined to this test. Make
// sensor snapshots before building either the denominator or the oracle.
extension RoomTourTests {
  @Test func compareRoomTours() async throws {
    for site in ["home", "factory", "ranch"] {
      for seed in 1...(site == "home" ? 8 : 4) {
        try await Self.compare(site, UInt64(seed))
      }
    }
  }

  private static func compare(_ site: String, _ seed: UInt64) async throws {
    #if SCAN_PROBE
      let fixture = try Site(site == "home" ? "homes" : site, seed: seed)
      let world = fixture.world
    #else
      let world: SimulatedWorld
      switch site {
      case "home": world = SimulatedWorld(home: 1, seed: seed)
      case "factory": world = try SimulatedWorld(site: .factory, seed: seed).launching(at: [2, -5])
      case "ranch":
        world = try SimulatedWorld(site: .property, seed: seed).launching(at: [20, 32.5])
      default: fatalError("Unknown fixture")
      }
    #endif
    var space = world.space
    if let door = world.doorway {
      space.outline = space.outline.map { [$0.x, max(door.z, $0.y)] }
    }
    space.floor = world.launch.position.y - SimulatedWorld.profile.halfExtents.y
    space.throughDoorways = false
    func confirmed(_ name: String, _ outline: [SIMD2<Double>], _ error: Double) -> Area {
      let p = AreaProposal(id: name, name: name, source: .drawn, outline: outline, error: error)
      return p.confirmedByPersonPress(shown: p, at: 1)!
    }
    let area = confirmed(site, space.outline, 0.1)
    // Explicitly drawn wire exclusion from the ranch mission fixture.
    let avoid =
      site == "ranch"
      ? [confirmed("wire", [[-42, 37.12], [42, 37.12], [42, 41.127], [-42, 41.127]], 0.2)] : []
    #if SCAN_PROBE
      let scan = fixture.spin()
    #else
      let scan = world.spinScan(rgb: false, extended: true)
    #endif
    let mission = Mission(
      scan: [area], mayFly: [area], avoid: avoid,
      launches: [scan.launch.position], heightLimit: space.ceiling)
    let planner = RoomTour(
      mission: mission, profile: SimulatedWorld.profile,
      launch: scan.launch.position, roof: site != "ranch")!
    #if SCAN_PROBE
      let measured = try fixture.launchScan(mode: "measured")
      let local = try await localMap(measured, space: world.space, mission: mission)
      let modes = ["kind", "measured", "wall", "quarter", "furniture", "offset"]
    #else
      let modes = ["kind"]
    #endif
    var savedSurface = Surface(world)
    if site == "home" {
      for key in savedSurface.buckets.keys {
        savedSurface.buckets[key]?.removeAll { $0.centre.z < space.outline[0].y }
      }
      savedSurface.area = savedSurface.remaining.reduce(0) { $0 + $1.area }
    }
    for mode in modes {
      var sketch = RoomSketch()
      #if SCAN_PROBE
        var survey =
          mode == "measured"
          ? local : Survey(volume: Volume(space: space, launch: scan.launch.position))
        survey.volume.mission = mission
        for d in damage(
          mode, frames: mode == "measured" ? measured.keyframes : scan.keyframes, world: world,
          edge: space.outline[0].y)
        {
          sketch.observe(d)
        }
      #else
        var survey = Survey(volume: Volume(space: space, launch: scan.launch.position))
        survey.volume.mission = mission
        for frame in scan.keyframes {
          survey.observe(frame.depth, spin: true)
          sketch.observe(frame.depth)
        }
        try survey.volume.mesh(scan)
      #endif
      survey.volume.ground = false
      func proposal() throws -> (RoomRoute, Double) {
        let start = DispatchTime.now().uptimeNanoseconds
        let route: RoomRoute?
        #if SCAN_PROBE
          route =
            planner.wide
            ? planner.overview(sketch, map: survey.volume, seconds: 540)
            : planner.plan(sketch, map: survey.volume)
        #else
          route = planner.plan(sketch, map: survey.volume)
        #endif
        guard let plan = route, !plan.views.isEmpty,
          plan.path.first == planner.home, plan.path.last == planner.home
        else {
          #if SCAN_PROBE
            return (RoomRoute(views: [], path: [planner.home], seconds: 0, pairedArea: 0), 0)
          #else
            throw DroneFailure.refused("No tour for \(site) \(seed)")
          #endif
        }
        let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
        precondition(
          zip(plan.path, plan.path.dropFirst()).allSatisfy {
            mission.allows(from: $0, to: $1, halfExtents: planner.hull)
          })
        return (plan, ms)
      }
      let (initial, cold) = try proposal()
      #if SCAN_PROBE
        let grade = planner.ground(sketch, map: survey.volume).slope
        let loops = planner.wide ? [] : planner.passes(sketch, map: survey.volume, seconds: 540)
      #endif
      // Synthetic replay from the launch hover. No flight or free votes
      // to get to the hypothetical next position.
      for i in 0..<12 {
        let pose = SimulatedWorld.pose(
          at: planner.home, yaw: Double(i % 4) * .pi / 2,
          pitch: [-0.8, 0, 0.8][i / 4])
        #if SCAN_PROBE
          let d = world.phoneDepth(camera: pose, time: 30 + Double(i) / 4)
        #else
          var d = world.depth(camera: pose, width: 64, height: 36, time: 30 + Double(i) / 4)
          d.relativeError = 0.025
          d.positionBound = 0.04
          for j in d.metres.indices where d.metres[j] > 5 { d.metres[j] = 0 }
        #endif
        survey.observe(d)
        sketch.observe(d)
      }
      #if !SCAN_PROBE
        precondition(!survey.sightings.isEmpty)
      #endif
      let (grown, ms) = try proposal()

      let surface = savedSurface
      func score(_ plan: RoomRoute) -> String {
        var trial = surface
        #if SCAN_PROBE
          var footprint: Footprint? = Footprint(world)
        #else
          var footprint = site == "home" ? Footprint(world) : nil
        #endif
        var count = 0
        if var clipped = footprint {
          for key in clipped.buckets.keys {
            clipped.buckets[key]?.removeAll { $0.p.z < space.outline[0].y }
            count += clipped.buckets[key]?.count ?? 0
          }
          footprint = clipped
        }
        for v in plan.views {
          let q = SimulatedWorld.pose(at: v.position, yaw: v.yaw, pitch: v.pitch)
          let exposure = Exposure(time: 0, body: q, camera: q, velocity: .zero, world: world)
          trial.observe(exposure)
          footprint?.observe(exposure)
        }
        let result = String(format: "%.2f", 100 * trial.coverage)
        guard let footprint else { return result }
        return result
          + String(
            format: " %.2f %.2f", 100 * Double(footprint.wide) / Double(count),
            100 * Double(footprint.fine) / Double(count))
      }
      func summary(_ route: RoomRoute, _ time: Double) -> String {
        let bad = zip(route.path, route.path.dropFirst()).filter { a, b in
          !clear(world, planner.hull, a, b)
        }.count
        return String(
          format: "%d %.1f %.1f %.1f %d ", route.views.count, route.metres,
          route.seconds, time, bad) + score(route)
      }
      #if SCAN_PROBE
        print(
          "PLAN", site, seed, mode, summary(initial, cold), summary(grown, ms), grade.x, grade.y)
        var views = [RoomView]()
        var spent = 0.0
        var path = [planner.home]
        for (i, loop) in loops.enumerated() {
          views += loop.views
          spent += loop.seconds
          path += loop.path.dropFirst()
          let combined = RoomRoute(views: views, path: path, seconds: spent, pairedArea: 0)
          print("PASS", site, seed, mode, i + 1, summary(combined, 0))
        }
        if mode == "kind" && !planner.wide {
          let start = DispatchTime.now().uptimeNanoseconds
          let oracle = try reference(planner, world, surface)
          print(
            "ORACLE", site, seed,
            summary(oracle, Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6))
        }
      #else
        let start = DispatchTime.now().uptimeNanoseconds
        let oracle = try reference(planner, world, surface)
        let elapsed = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
        let row = [
          site, String(seed), summary(initial, cold), summary(grown, ms), summary(oracle, elapsed),
        ]
        try FileHandle.standardOutput.write(
          contentsOf: Data((row.joined(separator: " ") + "\n").utf8))
      #endif
    }
  }

  static func clear(_ world: SimulatedWorld, _ hull: P, _ a: P, _ b: P) -> Bool {
    for p in [a, b] where p.y <= world.groundHeight(x: p.x) + hull.y + abs(world.slope) * hull.x {
      return false
    }
    return !world.boxes.dropFirst().contains { $0.intersects(from: a, to: b, halfExtents: hull) }
  }

  static func reference(_ planner: RoomTour, _ world: SimulatedWorld, _ surface: Surface) throws
    -> RoomRoute
  {
    if !planner.wide {
      let tour = Tour(world, mission: planner.mission, plan: Footprint(world), surface: surface)
      let views = tour.views.map { RoomView(node: 0, position: $0.p, yaw: $0.yaw, pitch: $0.pitch) }
      let pad = RoomView(node: 0, position: planner.home, yaw: 0, pitch: 0)
      var path = [planner.home]
      var previous = pad
      var seconds = 0.0
      for view in views + [pad] {
        guard let bends = tour.route(previous.position, view.position) else {
          throw DroneFailure.refused("No reference route")
        }
        var distance = 0.0
        for p in bends {
          distance += (path.last! - p).norm
          path.append(p)
        }
        seconds += previous.seconds(to: view, metres: distance, rate: planner.turnRate)
        previous = view
      }
      return RoomRoute(views: views, path: path, seconds: seconds, pairedArea: surface.area)
    }
    // Tour is home-only. Use the same coarse candidate graph and optimiser
    // as the proposal, with analytic faces, obstructions and line of sight.
    var patches = [RoomPatch]()
    for key in surface.buckets.keys.sorted(by: { ($0.x, $0.y) < ($1.x, $1.y) }) {
      let bucket = surface.buckets[key]!
      for i in stride(from: 0, to: bucket.count, by: 25) {
        let p = bucket[i]
        patches.append(RoomPatch(centre: p.centre, normal: p.normal, area: 25 * p.area))
      }
    }
    let reach = Reachability(world)
    guard
      let route = planner.solve(
        patches, clear: { clear(world, planner.hull, $0, $1) },
        visible: { patch, point in
          let start = patch.centre + patch.normal * 0.00001
          return !reach.objects(point).contains { $0.intersects(from: start, to: point) }
        })
    else { throw DroneFailure.refused("No reference graph") }
    return route
  }
}
