#if SORTIE_PLANS
  import DroneKit
  import DroneSimulated
  import Foundation
  import Testing
  @testable import Compare

  @Test func ceilingPlanGeometryWithoutFlying() throws {
    var seen = Set<String>()
    for n in UInt64(1)...40 {
      let site = try Site("homes", seed: n)
      let world = site.world
      let area = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
      let mission = Mission(scan: [area], mayFly: [area], heightLimit: world.space.ceiling)
      let legal = try LegalViews(world, mission: mission)
      #expect(!legal.regions.isEmpty)
      if n <= 8 {
        let original = SimulatedWorld(home: Int(n % 8), seed: n)
        #expect(original.boxes == world.boxes && original.space == world.space)
        continue
      }
      let plan = try HomePlan(n)
      #expect(plan.world.boxes == world.boxes)
      #expect(plan.areas.allSatisfy { (8...60).contains($0) })
      #expect(plan.doors.allSatisfy { door in legal.regions.contains { $0.contains(door) } })
      let signature = world.boxes.map { "\($0.low)..\($0.high)" }.joined(separator: "/")
      #expect(seen.insert(signature).inserted)
      let patches = Surface(world, allPatches: true)
      let visible = patches.remaining.contains {
        $0.area > 0 && legal.status($0.centre, $0.normal) == .paired
      }
      #expect(visible)
      print("geometry", n, plan.shape, plan.areas, plan.doors.count, plan.count)
    }
    #expect(seen.count == 32)
    #expect(throws: (any Error).self) { try Site("homes", seed: 41) }
    for n in UInt64(1)...40 {
      let site = try Site("home", seed: n)
      #expect(site.world.boxes == SimulatedWorld(home: 1, seed: n).boxes)
    }
  }
#endif
