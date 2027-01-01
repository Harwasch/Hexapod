import DroneKit
import Foundation

@testable import DroneSimulated

@main struct Replay: Decodable {
  let folder, cache: String?
  let legacyRoom, roomOnly: Bool?
  let seed: UInt64
  let layout: Int
  let plan: UInt64?
  let launch: P
  let room: [SIMD2<Double>]?
  let thresholdZ, doorX: Double?
  let ceiling: String?
  let cameras: [Pose]
  let motion: [PairBlur.Motion]?
  struct Result: Encodable {
    let flight: ReachScore.Report
    let projection: ReachScore.Report?
    let blur: PairBlur.Report?
  }
  let stops: [Pose]?
  let extra: [[P]]

  static func main() {
    do {
      let data = FileHandle.standardInput.readDataToEndOfFile()
      try JSONDecoder().decode(Self.self, from: data).score()
    } catch {
      FileHandle.standardError.write(Data("Reachable replay: \(error)\n".utf8))
      exit(1)
    }
  }

  func score() throws {
    var world = try plan.map { try HomePlan($0).world }
      ?? SimulatedWorld(home: layout, seed: seed)
    for bounds in extra {
      guard bounds.count == 2, (bounds[1] - bounds[0]).min() > 0 else {
        throw DroneFailure.refused("Invalid saved object")
      }
      world.boxes.append(SimBox(bounds[0], bounds[1], .brass, 0x453e35))
    }
    if launch != world.launch.position {
      world = try world.launching(at: [launch.x, launch.z])
      guard world.launch.position == launch else { throw DroneFailure.refused("Unknown launch") }
    }
    let outline = world.space.outline
    let start = outline.map { SIMD2($0.x, max($0.y, world.doorway?.z ?? $0.y)) }
    let proposal = AreaProposal(
      id: "lot", name: "Home", source: .parcel, outline: roomOnly == true ? start : outline, error: 0.1)
    guard world.doorway?.z == thresholdZ, world.doorway?.x == doorX,
      room == nil || start == room, let area = proposal.confirmedByPersonPress(shown: proposal, at: 0)
    else { throw DroneFailure.refused("Saved outline differs from simulator") }
    let mission = Mission(
      scan: [area], mayFly: [area], launches: [world.launch.position],
      heightLimit: world.space.ceiling)
    let mask = try ReachScore(
      world, mission: mission, beside: folder.map { URL(fileURLWithPath: $0) },
      shared: cache.map { URL(fileURLWithPath: $0) })
    if let motion, motion.count != cameras.count {
      throw DroneFailure.refused("Missing motion")
    }
    let blur = motion.map(PairBlur.init)
    func report(_ poses: [Pose], blur: PairBlur? = nil) -> ReachScore.Report {
      var report = mask.score(poses, ceiling: ceiling, blur: blur)
      // Offline/flight.py clipped the legacy patch list at the centre,
      // before observation, without the v1 outward offset.
      if legacyRoom == true, let z = thresholdZ {
        var clipped = mask.old
        for key in clipped.buckets.keys { clipped.buckets[key]?.removeAll { $0.centre.z < z } }
        clipped.area = clipped.remaining.reduce(0) { $0 + $1.area }
        for (i, pose) in poses.enumerated() {
          clipped.observe(Exposure(
            time: Double(i) / 4, body: pose, camera: pose, velocity: .zero, world: world))
        }
        report.room.surface.legacyWeight = clipped.area
        report.room.surface.legacySeen = clipped.seen
        report.room.surface.legacy = clipped.coverage
      }
      return report
    }
    let results = Result(flight: report(cameras, blur: blur),
      projection: stops.map { report($0) }, blur: blur?.report)
    let output = JSONEncoder()
    output.outputFormatting = [.sortedKeys]
    try FileHandle.standardOutput.write(contentsOf: output.encode(results))
  }
}
