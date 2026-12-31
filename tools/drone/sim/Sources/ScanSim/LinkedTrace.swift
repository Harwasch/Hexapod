import DroneKit
import DroneSimulated
import Foundation

/// Track F writes one JSON line per exposure, even for erased packets.
/// The direct arm is a control. It must never fill a missing decoded fix.
struct LinkedTrace: Decodable {
  let file: String
  let seed: UInt64
  let world: Int
  let heldOut: Bool

  struct Picture: Decodable {
    struct Link: Decodable { let lost, packets: Int }
    struct Fix: Decodable {
      let lock: Bool
      let state: PoseEstimate.State
      let body: Pose?
      let error, sigma: Double?
      let confidence: Double
      let source: PoseEstimate.Source?
      let velocityError: Double?
    }
    let n: Int
    let time, evaluated: Double
    let camera, body: Pose
    let decoded, glare: Bool
    let link: Link
    let direct: Fix
    let fix: Fix?
  }
}

extension Trace {
  init(linked entry: LinkedTrace, root: URL) throws {
    let invalid = DroneFailure.refused("Invalid linked trace")
    guard (0...11).contains(entry.world), !entry.file.isEmpty else { throw invalid }
    let lines = try String(contentsOf: root.appendingPathComponent(entry.file), encoding: .utf8)
      .split(whereSeparator: { $0.isNewline })
    guard (1...7500).contains(lines.count) else { throw invalid }
    let decoder = JSONDecoder()
    name = URL(fileURLWithPath: entry.file).lastPathComponent
    heldOut = entry.heldOut
    var site = ScanSim.world(entry.world, seed: entry.seed)
    var previous: LinkedTrace.Picture?
    var erased = 0
    var raw = 0
    var pairedLoss = 0
    for (i, line) in lines.enumerated() {
      let row = try decoder.decode(LinkedTrace.Picture.self, from: Data(line.utf8))
      let p = row.body.position
      guard row.n == i, p.norm < 1000, (p - row.camera.position).norm < 1,
        row.link.packets >= 0, (0...row.link.packets).contains(row.link.lost),
        row.time > (previous?.time ?? -.infinity),
        row.evaluated > (previous?.evaluated ?? -.infinity)
      else { throw invalid }
      if i == 0 {
        // F recorded the first linked tapes with a 6 cm half-height.
        // Recognize that exact mounting height only in the offline
        // importer. Do not widen the accepted launch neighbourhood.
        let oldHeight = site.groundHeight(x: p.x) + 0.06
        var reference = p
        if abs(p.y - oldHeight) < 1e-8 {
          reference.y = site.groundHeight(x: p.x) + SimulatedWorld.profile.halfExtents.y
        }
        if (site.launch.position - reference).norm > 0.01 {
          site = try site.launching(at: .init(p.x, p.z))
          guard (site.launch.position - reference).norm <= 0.01 else { throw invalid }
        }
      }
      let velocity = previous.map { (p - $0.body.position) / (row.time - $0.time) } ?? .zero
      let missing = !row.decoded || row.link.lost > 0
      guard missing == (row.fix == nil) else { throw invalid }
      let frame = Observation(
        time: row.time, delay: row.evaluated - row.time, camera: row.camera,
        velocity: velocity, glare: row.glare, codecLoss: missing ? 1 : 0, encoded: true)
      guard frame.valid else { throw invalid }
      var result = Outcome.lost
      if let fix = row.fix, fix.lock {
        guard fix.state == .locked, let q = fix.body, let sigma = fix.sigma,
          let e = fix.error, abs((p - q.position).norm - e) < 1e-6
        else { throw invalid }
        let residual = Residual(
          metres: e, sigma: sigma, confidence: fix.confidence,
          velocityError: fix.velocityError ?? 0.05)
        guard residual.valid else { throw invalid }
        // F's camera-only harness has no GPS. A future aided trace can
        // supply the source explicitly.
        result = Outcome(camera: fix.source != .gps, residual: residual)
      }
      if missing { erased += 1 }
      if row.direct.lock {
        raw += 1
        if !result.camera { pairedLoss += 1 }
      }
      frames.append((frame, result))
      previous = row
    }
    world = site
    source =
      "F \(name) world \(entry.world) seed \(entry.seed) rows \(lines.count) erased \(erased) raw locks \(raw) raw only \(pairedLoss) \(heldOut ? "held out" : "train")"
  }
}
