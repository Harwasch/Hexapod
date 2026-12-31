import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Differential diagnostic, independent of the plant. Each row sees the
// same decoded exposure and packet stamps. These deterministic stress
// values are assumptions, not estimates from real Neo 2 observations.
private enum Fault: String, CaseIterable {
  case realistic, missing, zero, encoded, drift, wrong, camera

  var mode: AircraftReadings.Mode {
    switch self {
    case .missing, .camera: return .missing
    case .zero: return .zero
    case .wrong: return .wrong
    default: return .realistic
    }
  }

  func enqueue(_ receiver: inout AircraftReadings, _ row: Exposure) {
    var p = row.telemetry
    // The recorded speed sample is already delayed by the original
    // simulated 40 ms. Give the new receiver its physical sample time.
    p.receivedAt -= 0.04
    if self == .encoded || self == .drift, let v = p.velocity {
      // Stress exactly 5% total scale before packet rounding. The
      // receiver still adds its slow correlated bias and read noise.
      p.velocity = v * (1.05 / receiver.speedScale)
    }
    receiver.enqueue(p)
  }

  func read(_ receiver: inout AircraftReadings, _ row: Exposure) -> Telemetry {
    var decoded = receiver.receive(at: row.receipt)
    if self == .drift, var angles = decoded.attitude {
      let drift = min(50, (decoded.receivedAt * 50 / 15).rounded()) * Double.pi / 1800
      angles.y = atan2(sin(angles.y + drift), cos(angles.y + drift))
      decoded.attitude = angles
    }
    if self == .camera {
      decoded.attitude = nil
      decoded.height = nil
      decoded.velocity = nil
    }
    return decoded
  }
}

private struct Exposure {
  let frame: CameraFrame?
  let receipt: Double
  let telemetry: Telemetry
  let truth: Pose
  let ranges: [Float]
  let speed: P
  let region: Bool
}

extension Doorways {
  static func sensorComparison(_ root: String) async throws {
    let codec = try Codec()
    var failures = 0
    for site in ["optics", "door", "ranch", "creep"] {
      let passage = site == "door" || site == "creep"
      let ranch = site == "ranch"
      let seed: UInt64 = ranch ? 1 : (passage ? 101 : 2)
      let world =
        try ranch
        ? SimulatedWorld(site: .property, seed: seed).launching(at: [20, 32.5])
        : SimulatedWorld(home: 1, seed: seed)
      var start = world
      if passage { start.closeDoor() }
      var spin = ninthSpin(start)
      spin.keyframes.removeAll { $0.depth.positionBound == 0.06 }
      let rows: [PathSample]
      if passage {
        rows = (0..<150).map { sample(world, $0, site == "door" ? 0 : 5) }
      } else {
        let data = try String(contentsOfFile: root + "/" + site + ".jsonl", encoding: .utf8)
        rows = try data.split(separator: "\n").prefix(ranch ? 360 : 150).map {
          try JSONDecoder().decode(PathSample.self, from: Data($0.utf8))
        }
      }
      var frames = [Exposure]()
      var optics = try VirtualCamera(seed: seed)
      var random = seed
      for (i, row) in rows.enumerated() {
        if passage && i >= 30
          && world.clearance(
            at: row.body.position, halfExtents: SimulatedWorld.profile.halfExtents) <= 0
        {
          throw DroneFailure.refused("Collision on scripted passage")
        }
        let view = world.render(camera: row.camera, time: row.time)
        let image = try optics.expose(view, outdoor: ranch).0
        var f = try codec.decode(image)
        let link = row.link ?? LinkBudget(bytes: codec.bytes, seed: &random)
        f.time += Double(link.received) / 1000
        let a = rows[max(0, i - 1)]
        let b = rows[min(rows.count - 1, i + 1)]
        let v = (b.body.position - a.body.position) / (b.time - a.time)
        let ranges = (0..<64 * 36).map { j in
          let x = (2 * (j % 64) + 1) * view.depth.width / 128
          let y = (2 * (j / 64) + 1) * view.depth.height / 72
          return view.depth.metres[y * view.depth.width + x]
        }
        frames.append(
          Exposure(
            frame: link.lost == 0 ? f : nil, receipt: f.time, telemetry: row.rawTelemetry,
            truth: row.body, ranges: ranges, speed: v,
            region: passage && Passage.doorway.region(world, row, view)))
      }
      for fault in Fault.allCases where site != "creep" || fault == .realistic {
        failures += try await runFault(DroneTracker(), site, fault, spin, frames, root, world)
      }
    }
    if failures > 0 { exit(1) }
  }

  private static func runFault(
    _ tracker: isolated DroneTracker, _ site: String, _ fault: Fault,
    _ spin: SpinScan, _ frames: [Exposure], _ root: String, _ world: SimulatedWorld
  ) throws -> Int {
    try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
    var csv =
      "i,region,anchor,lock,error,bound,speed,dv,velocityBound,depth,keys,metric,rays,depthRMS,claim,sky,ms\n"
    var locks = 0
    var misses = 0
    var velocityMisses = 0
    var far = 0
    let name = site + "-" + fault.rawValue
    var receiver = AircraftReadings(world: world, mode: fault.mode)
    for row in frames { fault.enqueue(&receiver, row) }
    for (i, r) in frames.enumerated() {
      let info = fault.read(&receiver, r)
      guard let f = r.frame else { continue }
      let start = DispatchTime.now().uptimeNanoseconds
      let pose = tracker.track(f, telemetry: info)
      let depth = tracker.takeDepth()
      let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
      let stats = tracker.mapStats!
      var squared = 0.0
      var count = 0
      var sky = 0
      if let depth {
        guard depth.width == 64, depth.height == 36, depth.time == f.time else {
          throw DroneFailure.refused("Unexpected depth view")
        }
        for (z, d) in zip(depth.metres, r.ranges) where z > 0 {
          if d > 0 {
            let relative = Double((z - d) / d)
            squared += relative * relative
            count += 1
          } else {
            sky += 1
          }
        }
      }
      let rms = count == 0 ? Double.nan : sqrt(squared / Double(count))
      let e = ((pose.body?.position ?? P(repeating: .nan)) - r.truth.position).norm
      let dv = ((pose.velocity ?? .zero) - r.speed).norm
      let radius = pose.positionBound(age: 0)
      let vb = 3 * max(0.01, pose.velocityError)
      if pose.usableLock {
        locks += 1
        if r.region { far += 1 }
        if !(e <= radius) { misses += 1 }
        if !(dv <= vb) { velocityMisses += 1 }
      }
      csv +=
        "\(i),\(r.region ? 1:0),\(stats.anchored),\(pose.usableLock ? 1:0),\(e),\(radius),\(r.speed.norm),\(dv),\(vb),\(depth == nil ? 0:1),\(stats.keyframes),\(stats.metric),\(count),\(rms),\(depth?.relativeError ?? .nan),\(sky),\(ms)\n"
    }
    try csv.write(toFile: root + "/" + name + ".csv", atomically: true, encoding: .utf8)
    print("Simulated", name, locks, frames.count, far, "misses", misses, velocityMisses)
    return misses + velocityMisses
  }
}
