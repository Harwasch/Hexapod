import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSupport

private func ready(_ scan: SpinScan) async -> Bool {
  let tracker = DroneTracker()
  do {
    try await tracker.begin(scan: scan.padSpin, profile: SimulatedWorld.profile)
    return await tracker.startCheck.goodEnough
  } catch { return false }
}

private func walk(_ name: String) async throws {
  for seed in 1...18 {
    let site = try Site(name, seed: UInt64(seed), layout: seed % 8)
    let raw = site.padWalk()
    let turn = site.spin()
    let t = raw.keyframes.last!.depth.time + 0.5
    let old = await ready(turn)
    let walk = await ready(raw)
    let perfect = try stressed(turn, world: site.world, b: 0)
    // Truth label only. An entire boundary voxel plus the forced 4 cm
    // shift and 1.2% of 5 m covers any direct return forming a pad peak.
    let pad = turn.launch.position
    let allowance = Key.size + 0.04 + 0.012 * 5
    let reach = 0.278 + allowance
    let nearby = site.world.boxes.dropFirst().filter {
      $0.intersects(from: pad, to: pad + P(0, 0.20, 0), halfExtents: P(reach, allowance, reach))
    }
    print("pad-neighbours", name, seed, nearby.count)

    for (mode, scan) in [
      ("perfect", perfect), ("legacy", turn),
      ("measured", try site.finishWalk(raw, pictures: false)),
      ("pictures", try site.finishWalk(raw, pictures: true)),
    ] {
      let score = try await score(scan, world: site.world)
      #expect(score.inside == 0 && score.badShaft == 0 && score.free == score.shaft)
      let frames = scan.keyframes
      let bounds = frames.compactMap { $0.depth.launchBound }
      let sites = frames.reduce(0) { $0 + $1.depth.metres.filter { $0 > 0 }.count }
      let room = try? SpinRoom(
        mesh: SpinPictures.surface(frames), centre: frames[0].depth.camera.position, frames: frames)
      let eligible = mode == "legacy" || mode == "perfect" ? old : await ready(scan)
      print(
        "walk", name, seed, mode, t, old ? 1 : 0, walk ? 1 : 0, eligible ? 1 : 0,
        frames.count, sites, bounds.count, bounds.min() ?? -1, score.clear, score.shaft,
        score.inside, score.overlap, room == nil ? 0 : 1)
    }
  }
}

@Test func walkAudit() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_WALK"] == "1" else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for name in ["home", "factory", "ranch"] {
      group.addTask { try await walk(name) }
    }
    try await group.waitForAll()
  }
}

@Test func personAudit() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_PERSON"] == "1" else { return }
  for seed in 1...18 {
    let site = try Site("factory", seed: UInt64(seed))
    for policy in [ScanPerson.Policy.follow, .move] {
      let (end, person) = try await ScanPerson.prepare(
        site, policy: policy, tracker: DroneTracker(), mode: "legacy")
      let events = person.events
      let result = try await score(end.launchScan(), world: end.world)
      let prompts = events.map { $0.prompt.replacingOccurrences(of: " ", with: "-") }
      print(
        "advice", seed, policy.rawValue, person.ready ? 1 : 0, result.clear,
        events.filter { $0.action == "Move pad" }.count, events.last?.finished ?? 0,
        prompts.joined(separator: ","))
      if policy == .follow {
        #expect(!prompts.contains("Step-left") || !prompts.contains("Step-right"))
      }
    }
  }
}

// One additional movement for the tracker only. Keep this oracle control
// separate from any captures eligible for the measured flight harness.
@Test func lowerAtPadAudit() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_LOWER"] == "1" else { return }
  for seed in 1...18 {
    let site = try Site("factory", seed: UInt64(seed))
    var raw = site.padWalk()
    for i in 0...5 {
      let p = site.world.launch.position + P(0.008, 1.205 - 0.24 * Double(i), 0.008)
      let pose = SimulatedWorld.pose(at: p, yaw: 0)
      let time = Double(raw.keyframes.count) * 0.5
      raw.keyframes.append(site.phoneView(pose, time: time))
    }
    let ideal = await ready(raw)
    let measured = try site.finishWalk(raw, pictures: false)
    let checked = await ready(measured)
    print("lower", seed, ideal ? 1 : 0, checked ? 1 : 0)
  }
}

// Only score after measurement. Recover the exact render poses solely in
// this test, independently render the stereo grid, and count optimistic
// two-sigma endpoints. The fit and map never see this comparison.
@Test func rangeAudit() async throws {
  guard ProcessInfo.processInfo.environment["PHONE_RANGE"] == "1" else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for name in ["home", "factory", "ranch"] {
      group.addTask {
        var total = 0
        var tooFar = 0
        var noTruth = 0
        var below = 0
        var largest = 0.0
        for seed in 1...18 {
          let site = try Site(name, seed: UInt64(seed), layout: seed % 8)
          let raw = site.padWalk()
          let scan = try site.finishWalk(raw, pictures: true)
          let rendered = try stressed(raw, world: site.world, b: 0)
          for (measured, physical) in zip(scan.keyframes, rendered.keyframes) {
            let d = measured.depth
            let reference = site.world.depth(
              camera: physical.depth.camera, width: d.width, height: d.height)
            for j in d.metres.indices where d.metres[j] > 0 {
              total += 1
              let z = Double(d.metres[j])
              let truth = Double(reference.metres[j])
              guard truth > 0 && truth.isFinite else {
                noTruth += 1
                continue
              }
              if z * (1 - 2 * d.relativeError) > truth { tooFar += 1 }
              if z * (1 + 2 * d.relativeError) < truth { below += 1 }
              largest = max(largest, z * (1 - 2 * d.relativeError) - truth)
            }
          }
        }
        print("range-check", name, total, tooFar, below, noTruth, largest)
      }
    }
    try await group.waitForAll()
  }
}
