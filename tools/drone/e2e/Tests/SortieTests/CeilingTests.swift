import DroneKit
import Foundation
import Testing
@testable import DroneExplore
@testable import DroneSimulated
#if canImport(Compare)
  @testable import Compare
#else
  @testable import Sortie
#endif

private func sample(_ p: P, yaw: Double = 0, v: P = .zero) -> Exposure {
  let q = SimulatedWorld.pose(at: p, yaw: yaw)
  return Exposure(time: 1, body: q, camera: q, velocity: v, world: SimulatedWorld(home: 1, seed: 3))
}

@Test func ceilingFullResolutionRetainsAThinHitAndLeavesItsShadowUnknown() async throws {
  let e = sample([0,1.25,0])
  var d = e.picture().depth
  d.positionBound = 0
  let rays = CeilingRays()
  // An isolated off-stride pixel. The ordinary depth decimator skips it.
  let index = 137 * 480 + 239
  d.metres = Array(repeating: 0, count: 480 * 270)
  d.metres[index] = 1
  let clear = try rays.integrate(d)
  #expect(rays.pixels == 129600 && rays.hits.count == 1)
  let hit = Key(P(-0.0019, 1.24, -1))
  #expect(rays.hits.contains(hit))
  #expect(!clear.contains(Key(P(-0.003,1.24,-1.5))))
  #expect(!clear.contains(Key(P(0,1.25,0.5))))
  #if SORTIE_CEILING
    let explorer = DroneExplorer()
    let spin = SpinScan(vertices: [], triangles: [], keyframes: [], launch: e.world.launch)
    try await explorer.begin(scan: spin, space: e.world.space, profile: SimulatedWorld.profile, resume: nil)
    await explorer.ceilingObservation(d, clear: clear, hits: rays.hits)
    let map = await explorer.freeSpace() as? Volume
    #expect(map?.state(hit) == .solid)
    #expect(map?.state(Key(P(-0.003,1.24,-1.5))) == .unknown)
  #endif
  d.time += 0.1
  d.metres[index] = 2
  let later = try rays.integrate(d)
  #expect(!later.contains(hit) && rays.hits.contains(hit))
  #if SORTIE_CEILING
    await explorer.ceilingObservation(d, clear: later, hits: rays.hits)
    let next = await explorer.freeSpace() as? Volume
    #expect(next?.state(hit) == .solid)
  #endif
}

@Test func ceilingPoseHasZeroResidualAndBothVelocityWitnessesAgree() throws {
  let e = sample([0.1,1.2,0.3], yaw: 1.2, v: [0.25,0.03,-0.5])
  let pose = Ceiling.estimate(e, time: 1.08, arriving: e.velocity)
  let t = Ceiling.motion(Telemetry(receivedAt: 1.03, flight: .flying), at: e)
  #expect(pose.body == e.body && pose.camera == e.camera && pose.velocity == e.velocity)
  #expect(pose.error == 0.01 && pose.time == 1.08 && t.receivedAt == 1.03)
  let local = try #require(t.velocity)
  #expect((e.body.worldRate(local) - e.velocity).norm < 1e-12)
  #expect(Ceiling.both.depth && Ceiling.both.fix && !Ceiling.both.standIn)
  #expect(!Ceiling.map.fix && !Ceiling.pose.depth)
}

@Test func ceilingSpeedErrorCoversTheChangeSinceTheExposure() {
  let e = sample([0,1,0], v: [0.2,0,0])
  let pose = Ceiling.estimate(e, time: 1.08, arriving: [0.2,0.24,0])
  #expect(pose.velocity == e.velocity && pose.error == 0.01)
  #expect(abs(pose.velocityError * 3 - 0.24) < 1e-12)
  #expect(Ceiling.estimate(e, time: 1.08, arriving: e.velocity).velocityError == 0.01)
}

@Test func ceilingKeepsOnePacketUnchangedUntilTheNext() {
  var motion = CeilingMotion()
  let packet = Telemetry(receivedAt: 1.03, flight: .flying)
  let first = motion.replace(packet, at: sample([0,1,0], v: [0.2,0,0]))
  #expect(motion.replace(packet, at: sample([0,1.1,0], v: [0.5,0,0])) == first)
  let e = sample([0,1.2,0], v: [0.6,0,0])
  let next = Telemetry(receivedAt: 1.08, flight: .flying)
  #expect(motion.replace(next, at: e) == Ceiling.motion(next, at: e))
  let late = Ceiling.motion(Telemetry(receivedAt: 1.1, flight: .grounded), at: e)
  #expect(late.velocity == .zero && late.receivedAt == 1.1)
}

@Test func ceilingSingleInputArmsChangeOnlyTheMapView() throws {
  #expect([Ceiling.map, .pose, .both, .all, .tour, .distance, .mappose].map(\.depth)
    == [true, false, true, true, true, false, false])
  #expect([Ceiling.map, .pose, .both, .all, .tour, .distance, .mappose].map(\.fix)
    == [false, true, true, true, true, false, false])
  let e = sample([0,1.25,0])
  let image = e.picture()
  let frame = image.picture
  let tracked = SimulatedWorld.pose(at: [0.1,1.25,0], yaw: 0.02)
  let pose = PoseEstimate(time: frame.time, state: .locked, body: tracked, camera: tracked,
    velocity: .zero, error: 0.05, confidence: 1)
  var measured = image.depth
  measured.camera = tracked
  measured.relativeError = 0.02
  measured.metres[1000] *= 1.1
  measured.positionBound = pose.positionBound(age: 0)
  func view(_ arm: Ceiling, _ d: DepthView?) -> DepthView? {
    arm.mapped(d, ideal: image.depth, pose: pose, exposure: e, frame: frame)
  }
  var a = try #require(view(.distance, measured))
  #expect(a.metres == image.depth.metres && a.relativeError == image.depth.relativeError)
  #expect(a.camera == tracked && a.positionBound == pose.positionBound(age: 0))
  a = try #require(view(.mappose, measured))
  #expect(a.camera == e.camera && a.positionBound == 0.01)
  a.camera = measured.camera
  a.positionBound = measured.positionBound
  #expect(a == measured)
  #expect(view(.mappose, nil) == nil)
  for arm: Ceiling in [.map, .pose, .both, .all, .tour] { #expect(view(arm, measured) == measured) }
  #expect(Ceiling.distance.label == "CEILING, not a result · distance")
  #expect(Ceiling.mappose.label == "CEILING, not a result · mappose")
}

@Test func ceilingRefusesOnlyAnIntersectingPhysicalSweep() {
  let e = sample([0,1.25,0])
  let g = TrueGuard(world: e.world)
  var count = 0
  for v: P in [[0.1,0,0], [3,0,0], [0,-0.8,0], [0,0,0.5], [0,0,3]] {
    let wish = FlightWish(phase: .explore, velocity: v)
    let d = g.decide(wish, at: e, flight: .flying, launch: false)
    let b = e.body.position + v * (0.35 + v.norm / 2.4)
    let hit = e.world.boxes.contains {
      $0.intersects(from: e.body.position, to: b, halfExtents: SimulatedWorld.profile.halfExtents + 0.08)
    }
    #expect((d.reason == .blocked) == hit)
    if hit { count += 1 }
  }
  #expect(count > 0 && count < 5)
}

@Test func ceilingTourPlansClearLegsAndKeepsTimeToLand() throws {
  let site = try Site("home", seed: 3)
  let target = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
  let mission = Mission(scan: [target], mayFly: [target], launches: [site.world.launch.position],
    heightLimit: site.world.space.ceiling)
  let plan = Footprint(site.world)
  var trial = Surface(site.world)
  let tour = Tour(site.world, mission: mission, plan: plan, surface: trial)
  #expect(tour.horizontal > 0 && tour.horizontal < tour.views.count)
  for stop in tour.views {
    trial.observe(Exposure(time: 0, body: stop.camera, camera: stop.camera,
      velocity: .zero, world: site.world))
  }
  print(Ceiling.warning, "candidate projection only", tour.views.count, trial.coverage)
  #expect(trial.coverage > 0.90)
  let g = TrueGuard(world: site.world)
  #expect(tour.views.count > 1 && plan.coarse == 0)
  var p = tour.home
  for b in tour.views.map(\.p) + [tour.home] {
    for q in try #require(tour.route(p,b)) {
      #expect(!g.cuts(p,q))
      p = q
    }
  }
  var history = try TourHistory(tour, prior: nil)
  history.cameras = tour.views.map(\.camera)
  history.batteries = 1
  history.next = tour.horizontal
  let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: file) }
  try JSONEncoder().encode(history).write(to: file)
  let replay = try TourHistory(tour, prior: file.path)
  #expect(replay.score(site.world).surface == trial.coverage && tour.index == tour.horizontal)
  let returnWish = tour.wish(sample(tour.home), remaining: 34)
  #expect(tour.returning && returnWish.phase == .land)
  #expect(g.decide(returnWish, at: sample(tour.home), flight: .flying, launch: false).action == .land)
}

@Test func ceilingCannotPhotographCellsEmbeddedInTheSideWalls() throws {
  for seed in 1...8 {
    let site = try Site("home", seed: UInt64(seed))
    let plan = Footprint(site.world)
    let n = Ceiling.sealed(plan, world: site.world)
    print(Ceiling.warning, "home", seed, "embedded", n, "of", plan.total)
    #expect(n * 10 > plan.total)
  }
}

@Test func ceilingLegalViewsExcludeEmbeddedCellsAndDisconnectedCameras() throws {
  let site = try Site("home", seed: 3)
  let area = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.world.space.ceiling)
  let v = try LegalViews(site.world, mission: mission)
  let up = P(0,1,0)
  for gsd in [0.01,0.0025] {
    #expect(v.status([1.5,0,-5], up, gsd: gsd) == .impossible)
    #expect(v.status([0,0,0], up, gsd: gsd) == .paired)
  }
  #expect(v.status([0,site.world.space.ceiling,0], -up) == .paired)
  #expect(v.regions.allSatisfy { mission.allows($0.centre, halfExtents: LegalViews.hull) })
  var closed = site.world
  closed.closeDoor()
  let blocked = try LegalViews(closed, mission: mission)
  #expect(!blocked.regions.contains { $0.centre.z < -4 })
  #expect(blocked.status([0,0,-5], up) == .impossible)
}

@Test func ceilingFrozenScorePreservesLegacyAndCountsOnlyPhotographableTargets() throws {
  let site = try Site("home", seed: 3)
  let area = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.world.space.ceiling)
  let mask = try ReachScore(site.world, mission: mission)
  let poses = [-0.4,0.4].map { SimulatedWorld.pose(at: [$0,1.3,0], yaw: 0, pitch: -1.48) }
  var original = Footprint(site.world)
  var old = Surface(site.world)
  for p in poses {
    let e = Exposure(time: 1, body: p, camera: p, velocity: .zero, world: site.world)
    original.observe(e)
    old.observe(e)
  }
  let a = mask.score(poses, ceiling: nil)
  let b = mask.score([], ceiling: nil)
  #expect(a.version == "reachable-v1")
  let full = try #require(a.home), empty = try #require(b.home)
  #expect(full.surface.legacy == old.coverage)
  #expect(full.coarse.legacy == original.coarse && full.close.legacy == original.close)
  #expect(full.coarse.embedded == 114 && full.coarse.reachable <= 426)
  #expect(full.close.seen > 0 && full.surface.seen > 0)
  #expect(full.surface.reachable == empty.surface.reachable && empty.surface.seen == 0)
  #expect(full.coarse.reachable == empty.coarse.reachable && empty.coarse.seen == 0)
  print("Mask unresolved", full.surface.unresolved, full.coarse.unresolved, full.close.unresolved)
}

@Test func ceilingPermissionCanExcludeViewsEvenWithAnOpenDoor() throws {
  let site = try Site("home", seed: 3)
  let room = site.startingRoom
  let area = try #require(room.confirmedByPersonPress(shown: room, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.world.space.ceiling)
  let legal = try LegalViews(site.world, mission: mission)
  let door = try #require(site.world.doorway)
  #expect(!legal.regions.isEmpty)
  #expect(legal.regions.allSatisfy { $0.lo.z > door.z && mission.allows($0.centre, halfExtents: LegalViews.hull) })
  // Looking back towards the far wall through the door is legal. Looking
  // at the reverse of the divider requires actually crossing the boundary.
  #expect(legal.status([0.8, 1, door.z - 0.12], [0,0,-1]) == .impossible)
  let lot = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
  let whole = Mission(scan: [lot], mayFly: [lot], heightLimit: site.world.space.ceiling)
  let open = try LegalViews(site.world, mission: whole)
  #expect(open.status([0.8, 1, door.z - 0.12], [0,0,-1]) == .paired)
}

@Test(arguments: [Ceiling.stated, .tight, .holes])
func ceilingDistanceSplitPreservesAllOtherFields(_ arm: Ceiling) throws {
  let e = sample([0, 1.25, 0], yaw: 0.3)
  let frame = e.picture().picture
  let tracked = SimulatedWorld.pose(at: [0.12, 1.25, 0], yaw: -0.1)
  let pose = PoseEstimate(time: frame.time, state: .locked, body: tracked, camera: tracked,
    velocity: .zero, error: 0.05, confidence: 1)
  let truth = e.world.depth(camera: e.camera, lens: frame.lens, width: 64, height: 36)
  var d = truth
  d.camera = tracked
  d.time = frame.time
  d.positionBound = pose.positionBound(age: 0)
  d.relativeError = 0.085
  d.texture = 0.21
  d.clearRanges = .init(metres: d.metres, confidence: Array(repeating: 0.8, count: d.metres.count))
  #if SORTIE_OBSTACLE_WARNINGS
    d.possibleObstacles = d.metres
  #endif
  for i in d.metres.indices { d.metres[i] = i % 2 == 0 ? 0 : 17 }
  func change(_ view: DepthView?) -> DepthView? {
    arm.mapped(view, ideal: nil, pose: pose, exposure: e, frame: frame)
  }
  #expect(change(nil) == nil)
  var expected = d
  if arm == .tight {
    expected.relativeError = e.picture().depth.relativeError
    #expect(arm.label.contains("UNSAFE"))
  } else {
    for i in stride(from: arm == .holes ? 0 : 1, to: d.metres.count, by: 2) {
      expected.metres[i] = truth.metres[i]
    }
  }
  #expect(expected != d)
  #expect(change(d) == expected)
  #expect(!arm.standIn && !arm.fix && !arm.depth)
}

@Test func ceilingBlurAuditsTheScoredPairWithoutSelectingAnother() throws {
  let site = try Site("home", seed: 3)
  let area = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.world.space.ceiling)
  let mask = try ReachScore(site.world, mission: mission)
  let poses = [-0.4, 0.4].map { SimulatedWorld.pose(at: [$0, 1.3, 0], yaw: 0, pitch: -1.48) }
  let cameras = poses + poses
  let still = PairBlur.Motion(velocity: .zero, angular: 0)
  let fast = PairBlur.Motion(velocity: .zero, angular: 0.5)
  let original = mask.score(cameras, ceiling: nil)
  for samples in [[fast, still, still, still], [still, fast, still, still]] {
    let audit = PairBlur(samples)
    let after = mask.score(cameras, ceiling: nil, blur: audit)
    let full = try #require(after.home)
    #expect(full.surface.score == original.home?.surface.score)
    #expect(after.room.coarse.score == original.room.coarse.score)
    #expect(full.close.score == original.home?.close.score)
    let a = try #require(audit.report.home)
    #expect(a.surface.pairs > 0 && a.surface.daylight == 0)
    #expect(a.coarse.pairs == Int(full.coarse.seen) && a.coarse.daylight == 0)
    #expect(a.close.pairs == Int(full.close.seen) && a.close.daylight == 0)
  }
  let slow = PairBlur.Motion(velocity: .zero, angular: 0.03)
  let audit = PairBlur([slow, still])
  _ = mask.score(poses, ceiling: nil, blur: audit)
  let room = audit.report.room.surface
  #expect(room.pairs > 0 && room.dim == 0 && room.room == room.pairs && room.daylight == room.pairs)
}

@Test func ceilingBlurUsesOpticalDepthWrappedTurnAndStrictLimit() {
  let audit = PairBlur([.init(velocity: [0.5, 0, 2], angular: 0)])
  audit.frame(0, camera: SimulatedWorld.pose(at: .zero, yaw: 0))
  #expect(audit.pixelsPerSecond(2) == 528)
  var count = PairBlur.Count()
  for rate in [30.0, 120, 800] { count.record(rate) }
  #expect(count.dim == 0 && count.room == 1 && count.daylight == 2)
  let wrapped = PairBlur.Motion.rate(yaw: 2 * .pi - 0.003, pitch: 0.004, dt: 0.05)
  #expect(abs(wrapped - 0.1) < 1e-12)
}

@Test func ceilingDirectionIndexMatchesLinearAtEveryBoundary() {
  let index = DirectionIndex()
  var points = [P]()
  for i in 0..<1200 {
    let t = Double(i) / 1200
    let ray = P(sin(t), cos(t), sin(5 * t))
    let unit = ray / ray.norm
    let exact = points.map { ($0 * unit).sum() }.min() ?? 1
    for limit in [exact.nextDown, exact, LegalViews.cosine] {
      #expect(index.paired(unit, limit) == points.contains { ($0 * unit).sum() <= limit })
    }
    points.append(unit)
    index.append(unit)
  }
}

@Test func ceilingMaskKeyCoversEveryStaticInput() throws {
  let site = try Site("home", seed: 3)
  let area = try #require(site.lot.confirmedByPersonPress(shown: site.lot, at: 0))
  let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.world.space.ceiling)
  let inputs = ReachInputs(site.world, mission: mission)
  let key = ReachInputs.hash(try inputs.encoded())
  func changed(_ mutate: (inout ReachInputs) -> Void) throws -> Bool {
    var copy = inputs
    mutate(&copy)
    return try ReachInputs.hash(copy.encoded()) != key
  }
  #expect(try changed { $0.version += "-next" })
  #expect(try changed { $0.profile.halfExtents.y += 0.01 })
  #expect(try changed { $0.profile.lens.fx += 0.01 })
  #expect(try changed { $0.launch.position.x += 0.1 })
  #expect(try changed { $0.space.ceiling += 0.1 })
  #expect(try changed { $0.doorway = nil })
  #expect(try changed { $0.slope += 0.1 })
  #expect(try changed { $0.allowed[0].y += 0.1 })
  #expect(try changed { $0.error += 0.01 })
  #expect(try changed { $0.height -= 0.01 })
  #expect(try changed { $0.solids[0].high.y += 0.01 })
  #expect(try changed { $0.solids[1].wire.toggle() })
  #expect(try changed { $0.solids.append(.init(low: .zero, high: [0.02, 1, 0.02], wire: false)) })
}

@Test func ceilingSortedGrazingDirectionsRetainInclusiveCutoff() {
  let index = DirectionIndex()
  var literal = [P]()
  for i in 0..<4096 {
    let t = 0.00001 * Double(i)
    let ray = P(cos(t), sin(t), 0)
    index.append(ray)
    literal.append(ray)
    if i % 32 == 0 {
      for a in [t, t - .pi / 12, .pi / 12, t + .pi] {
        let q = P(cos(a), sin(a), 0)
        let linear = literal.contains { ($0 * q).sum() <= LegalViews.cosine }
        #expect(index.paired(q, LegalViews.cosine) == linear)
      }
    }
  }
}

@Test func ceilingRanchRaysUseGlobalCoordinatesOutsideHomeTile() throws {
  var d = sample([20, 1.25, 32.5]).picture().depth
  d.positionBound = 0
  d.metres = Array(repeating: 0, count: 480 * 270)
  d.metres[137 * 480 + 239] = 1
  let rays = CeilingRays(moving: true)
  let clear = try rays.integrate(d)
  let hit = Key(P(19.9981, 1.24, 31.5))
  #expect(!clear.isEmpty && rays.hits.contains(hit))
  d.camera.position.x += 20
  _ = try rays.integrate(d)
  #expect(rays.hits.count == 2 && rays.hits.contains(hit))
}

@Test func ceilingDrawnRoomSkipsFarTargetsAndNeverPublishesAHome() throws {
  let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  defer { try? FileManager.default.removeItem(at: folder) }
  for n in [2, 6] {
    let site = try Site("homes", seed: UInt64(n))
    let proposal = site.startingRoom
    let area = try #require(proposal.confirmedByPersonPress(shown: proposal, at: 0))
    let mission = Mission(scan: [area], mayFly: [area], heightLimit: site.world.space.ceiling)
    let mask = try ReachScore(site.world, mission: mission, beside: folder)
    let blur = PairBlur([])
    let report = mask.score([], ceiling: nil, blur: blur)
    #expect(report.home == nil && blur.report.home == nil)
    #expect(report.room.surface.reachable > 0)
    #expect(mask.faces.remaining.allSatisfy(mask.inside))
    #expect(mask.wide.union(mask.fine).allSatisfy { $0.z >= mask.threshold })
    let full = ReachInputs(site.world, mission: mission)
    let clipped = ReachInputs(site.world, mission: mission, roomOnly: true)
    let uncut = try full.encoded(), roomBytes = try clipped.encoded()
    #expect(uncut != roomBytes)
    let name = "reachable-v1-room-" + ReachInputs.hash(roomBytes) + ".mask"
    #expect(FileManager.default.fileExists(atPath: folder.appendingPathComponent(name).path))
  }
}
