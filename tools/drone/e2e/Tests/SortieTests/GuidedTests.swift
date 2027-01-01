#if SORTIE_GUIDED
  import Foundation
  import Testing
  import DroneKit
  @testable import DroneSimulated
  @testable import DroneExplore
  #if canImport(Compare)
    @testable import Compare
  #else
    @testable import Sortie
  #endif

  @Test func ceilingGuidedFixturesProvokeMarginEncountersOffTheLaunchShaft() throws {
    for seed in 1...8 {
      let site = try Site("home", seed: UInt64(seed))
      let fixture = try RouteFixture(site, mode: "dark")
      let plan = fixture.record
      if seed == 3 { #expect(plan.stops.count == 69) }
      #expect(plan.objects.map(\.name) == ["leg", "cord", "pole"])
      var world = site.world
      fixture.install(in: &world)
      let again = try RouteFixture.place(plan.path, site.world)
      #expect(world.boxes.count == site.world.boxes.count + 3)
      let hull = SimulatedWorld.profile.halfExtents
      for (i, box) in world.boxes.suffix(3).enumerated() {
        let segment = plan.objects[i].segment
        #expect(again[i].low == box.low && again[i].high == box.high)
        #expect(
          !box.intersects(from: world.launch.position, to: [0, 4, 0], halfExtents: P(repeating: 1.4)))
        #expect(
          box.intersects(
            from: plan.path[segment], to: plan.path[segment + 1], halfExtents: hull + 0.08))
        for (a, b) in zip(plan.path, plan.path.dropFirst()) {
          #expect(!box.intersects(from: a, to: b, halfExtents: hull))
        }
      }
      if seed == 3 {
        let camouflaged = try RouteFixture(site, mode: "wall")
        var light = site.world
        camouflaged.install(in: &light)
        #expect(camouflaged.record.stops == plan.stops)
        for (a, b) in zip(world.boxes.suffix(3), light.boxes.suffix(3)) {
          #expect(a.low == b.low && a.high == b.high && a.tint != b.tint)
        }
      }
    }
  }

  @Test func ceilingGuidedRequiresMeasuredAirAndReturnBudget() throws {
    let site = try Site("home", seed: 3)
    let map = Volume(space: site.world.space, launch: site.world.launch.position)
    let body = SimulatedWorld.pose(at: [0, 1.26, 0], yaw: 0)
    let pose = PoseEstimate(
      time: 1, state: .locked, body: body, camera: body,
      velocity: .zero, error: 0.01, confidence: 1, velocityError: 0.01)
    let t = Telemetry(receivedAt: 1, flight: .flying, batteryPercent: 95, velocity: .zero)
    let guided = Guided([.init(p: [0, 1.26, -1], yaw: 0, pitch: -0.5)])
    for budget in [ReturnBudget.noKnownWayHome, .seconds(25)] {
      let wish = guided.wish(
        pose: pose, telemetry: t, now: 1, space: map, budget: budget,
        ordinary: FlightWish(phase: .explore, velocity: [1, 0, 0]))
      #expect(wish.velocity == .zero && guided.index == 0)
    }
  }
#endif
