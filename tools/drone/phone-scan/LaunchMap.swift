import Capture
import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSupport

// Positions and the room outline are held fixed across all three trials.
// No tracker, flight loop or aircraft. This is a necessary map check only.
private func measure(_ scan: SpinScan, space: ScanSpace) async throws -> (Int, Bool) {
  let explorer = DroneExplorer()
  let profile = SimulatedWorld.profile
  try await explorer.begin(scan: scan, space: space, profile: profile, resume: nil)
  let snapshot = await explorer.freeSpace()
  let map = try #require(snapshot as? Volume)
  let p = scan.launch.position
  // Match the diagnostic prism in out/depth/factory/launch.py, including its margin.
  let r = hypot(0.14, 0.14)
  let h = World(r, 0.06, r) + 0.08
  let distance = map.freeTravel(from: p, along: [0, 1, 0], halfExtents: h, limit: 1.32)
  let low = Key(p - h)
  let high = Key(p + World(0, 1.32, 0) + h)
  var free = 0
  for x in low.x...high.x {
    for y in low.y...high.y {
      for z in low.z...high.z where map.state(Key(x, y, z)) == .free { free += 1 }
    }
  }
  return (free, distance == 1.32)
}

@Test func launchMapReplay() async throws {
  for name in ["home", "factory", "ranch"] {
    var passed = [0, 0, 0]
    var free = passed
    var stamped = passed
    var count = 0
    for seed in 1...18 {
      let site = try Site(name, seed: UInt64(seed), layout: seed % 8)
      let original = site.spin()
      count += original.keyframes.count
      var unstamped = original
      for i in unstamped.keyframes.indices { unstamped.keyframes[i].depth.positionBound = nil }
      let measured = try site.launchScan(mode: "measured")
      for (i, scan) in [original, unstamped, measured].enumerated() {
        let (cells, ok) = try await measure(scan, space: site.world.space)
        let views = scan.keyframes.filter { $0.depth.positionBound != nil }.count
        print("map", name, seed, i, views, cells, ok)
        stamped[i] += views
        free[i] += cells
        if ok { passed[i] += 1 }
      }
    }
    print("total", name, "frames", count, "stamped", stamped, "free", free, "shafts", passed)
    #expect(stamped[0] == count)
    #expect(free[1] == 0 && passed[1] == 0)
  }
}

@Test func measuredRaysReachTheLaunchMap() async throws {
  let frame = try floorFrame(time: 1, shift: 24, reportedX: 0.51)
  let reference = try floorFrame(time: 2, shift: 0, reportedX: 0)
  let room = try SpinRoom(mesh: testBox(), centre: frame.depth.camera.position, frames: [frame])
  let before = try room.scan(launch: testPose)
  let after = try room.scan(launch: testPose, reference: reference)
  let bound = try #require(after.keyframes[0].depth.positionBound)
  let (old, _) = try await measure(before, space: room.space)
  let (new, _) = try await measure(after, space: room.space)
  print("control", "bound", bound, "free", old, new)
  // The 1.25 m bound used to clear ten cells via grazing rays.
  #expect(old == 0 && new == 0)
  var dense = after
  dense.keyframes[0].depth.positionBound = 0.01
  let (tight, _) = try await measure(dense, space: room.space)
  #expect(tight > 0)
}

@Test func measuredModeDiscardsFixtureBoundsAndCannotFallBack() throws {
  let site = try Site("home", seed: 1, layout: 1)
  #expect(throws: DroneFailure.self) { try site.launchScan(mode: "typo") }
  var input = try site.launchScan(mode: "legacy")
  var tap = try #require(input.keyframes.last)
  tap.depth.time += 1
  tap.picture.time += 1
  tap.depth.metres = Array(repeating: 0, count: tap.depth.metres.count)
  for i in input.keyframes.indices { input.keyframes[i].depth.positionBound = 0 }
  let scan = try registeredSpin(input, placement: tap)
  #expect(!scan.keyframes.isEmpty)
  #expect(
    scan.keyframes.allSatisfy { $0.depth.positionBound == nil && $0.depth.clearRanges == nil })
}

@Test func measuredBatchUsesTheSameHomeLayoutsAsTheProbe() throws {
  for seed in 1...18 {
    let site = try Site("homes", seed: UInt64(seed))
    #expect(site.world.home == seed % 8)
  }
}

@Test func placementSupportCannotComeFromADistantScan() async throws {
  let w = SimulatedWorld(home: 1)
  var scan = w.spinScan(extended: true)
  var tap = try floorFrame(time: 40, shift: 0, reportedX: 0, range: 0.75).depth
  tap.camera.position.y = 0.75
  let explorer = DroneExplorer()
  for present in [true, false] {
    if !present { tap.metres = tap.metres.map { _ in .nan } }
    scan.placementDepth = tap
    try await explorer.begin(
      scan: scan, space: w.space, profile: SimulatedWorld.profile, resume: nil)
    let snapshot = await explorer.freeSpace()
    let map = try #require(snapshot as? Volume)
    #expect(map.pad.contains(Key(scan.launch.position).column) == present)
  }
}

@Test func glassExclusionsWinBeforeAfterAndAcrossResume() async throws {
  let w = SimulatedWorld(home: 1)
  let p = w.launch.position + World(0, 1, 0)
  let glass = ScanExclusion.strip(
    from: [-0.1, 0], to: [0.1, 0], floor: 0, ceiling: 2, error: 0.03)
  var scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: w.launch)
  scan.exclusions = [glass]
  for first in [true, false] {
    var v = Volume(space: w.space, launch: w.launch.position)
    v.atlas = SurveyGrid(w.space)
    let key = Key(p)
    if first { try v.exclude(glass) }
    for _ in 0..<10 { v.mark(key, solid: false) }
    if !first { try v.exclude(glass) }
    v.pad.insert(key.column)
    #expect(v.state(key) == .solid)
    #expect(!v.open(key, lifting: false))
    #expect(!v.open(Key(w.launch.position), lifting: true))
    #expect(v.atlas?.covers(p, p) == false)
  }
  let explorer = DroneExplorer()
  try await explorer.begin(scan: scan, space: w.space, profile: SimulatedWorld.profile, resume: nil)
  let resume = try await explorer.saved()
  scan.exclusions = []
  try await explorer.begin(
    scan: scan, space: w.space, profile: SimulatedWorld.profile, resume: resume)
  let snapshot = await explorer.freeSpace()
  let result = try #require(snapshot as? Volume)
  #expect(result.state(Key(p)) == .solid)
  #expect(
    ScanExclusion.taps(
      from: .zero, ray: [0, 0, 1], other: [1, 0, 0], direction: [0, 0, 1], error: 0.02) == nil)
  let near = try #require(
    ScanExclusion.taps(
      from: .zero, ray: [0, 0, 1], other: [1, 0, 0], direction: [-1, 0, 2], error: 0.02))
  #expect(near.low.z < 2 && near.high.z > 2)
}

@Test func localFloorUsesOnlyThePlacementExposure() throws {
  let w = SimulatedWorld(home: 1)
  var v = Volume(space: w.space, launch: w.launch.position)
  var d = try floorFrame(time: 1, shift: 0, reportedX: 0, range: 0.75).depth
  d.camera.position.y = 0.77
  // A 2 cm common height shift must not consume the spread within the picture.
  v.measurePlacement(d, floor: 0)
  #expect(abs(v.padHeight - 0.02) < 1e-6)
  #expect(v.pad.contains(Key(w.launch.position).column))
  var bare = Volume(space: w.space, launch: w.launch.position)
  for i in d.metres.indices where i % d.width > d.width / 2 { d.metres[i] = .nan }
  bare.measurePlacement(d, floor: 0)
  #expect(bare.pad.isEmpty)
}

@Test func scaleCannotCertifyStereoEndpoints() throws {
  // A dense patch at a plausible distance can still be matched to the
  // background. Even exact pose and scale do not bound this error.
  var d = try floorFrame(time: 1, shift: 0, reportedX: 0, range: 0.75).depth
  d.camera.position.y = 0.75
  d.positionBound = 0
  let cell = Key(0, 1, 0)  // The near face must project entirely inside the image.
  #expect(CellProof(d, error: 0, ranges: nil).covers(cell, allowRanges: false))
  d.pictureOnly = true
  #expect(!CellProof(d, error: 0, ranges: nil).covers(cell, allowRanges: false))
  let w = SimulatedWorld(home: 1)
  var v = Volume(space: w.space, launch: w.launch.position)
  v.measurePlacement(d, floor: 0)
  #expect(v.pad.isEmpty)
}
