import Capture
import Foundation
import LiveSplat

struct ScanSurface: Sendable {
  let anchor: UUID
  let point, normal: SIMD3<Float>  // Anchor-local, after depth and winding tests.
}

struct StillRequest: Codable, Sendable {
  let time: Double
  let manual: Bool
  let origin: SIMD3<Float>
  let focal: Float
  var gyro, speed, distance, shutter: Double?
  var prediction: Double? {
    guard let gyro, let speed, let distance, let shutter else { return nil }
    return StillGate.prediction(gyro: gyro, speed: speed, distance: distance,
      focal: Double(focal), shutter: shutter)
  }
}

struct StillResult: Codable, Sendable {
  var frame: CaptureFrame?
  var edgePixels: Double?
  var pixelFormat: UInt32?
  var errorCode: Int?
  var outcome: ModelDiagnostics.Outcome
  var gained: Int
}

extension MeshPose {
  init?(frame: CaptureFrame) {
    let t = frame.transform.map(Float.init)
    guard t.count == 16, t.allSatisfy(\.isFinite) else { return nil }
    self.init(x: [t[0], t[4], t[8]], y: [t[1], t[5], t[9]],
      z: [t[2], t[6], t[10]], origin: [t[3], t[7], t[11]])
  }
}

/// The mesh queue and the replay reader both drive this reducer. One shutter
/// owns its depth-confirmed candidates until the JPEG write is acknowledged.
struct ModelSurvey {
  var coverage = MeshCoverage(rule: .model())
  private(set) var poses: [UUID: MeshPose] = [:]
  private(set) var gate = StillGate()
  private var exposure: (StillRequest, [ScanSurface])?
  var pending: Bool { exposure != nil }
  private(set) var finishing = false
  var canSeal: Bool { finishing && !pending }

  mutating func finish() { finishing = true }

  @discardableResult mutating func update(_ updates: [UUID: MeshPose], removed: [UUID]) -> Bool {
    let old = poses
    let changed = Set(updates.keys.filter { old[$0] != nil && old[$0] != updates[$0] })
    let moved = coverage.realign(changed: changed, removed: Set(removed)) { id, value, position in
      guard let before = old[id], let after = updates[id] else { return value }
      if position { return after.position(before.local(value)) }
      var inverse = before
      inverse.origin = .zero
      return after.rotate(inverse.local(value))
    }
    for id in removed { poses[id] = nil }
    poses.merge(updates) { _, new in new }
    return moved
  }

  private func world(_ hit: ScanSurface) -> (SIMD3<Float>, SIMD3<Float>)? {
    guard let pose = poses[hit.anchor] else { return nil }
    return (pose.position(hit.point), pose.rotate(hit.normal))
  }

  // Count equally sized visible surface voxels once, independent of tessellation density.
  func visibleCredit(_ hits: [ScanSurface]) -> Double {
    var seen = Set<SIMD3<Int32>>()
    var sum = 0.0
    for hit in hits {
      guard let (point, _) = world(hit), seen.insert(coverage.rule.key(point)).inserted else { continue }
      sum += 1 - Double(coverage.opacity(at: point))
    }
    return sum / Double(max(1, seen.count))
  }

  mutating func nominate(_ request: StillRequest, surfaces: [ScanSurface]) -> Int? {
    guard !pending, !finishing else { return nil }
    var keys = Set<SIMD3<Int32>>()
    for hit in surfaces {
      guard let (point, normal) = world(hit),
        coverage.still(point: point, normal: normal, camera: request.origin, time: request.time,
          focalPixels: request.focal, blurPixels: 0, commit: false) else { continue }
      keys.insert(coverage.rule.key(point))
      if keys.count >= gate.minimumCells { break }
    }
    guard gate.admit(time: request.time, manual: request.manual, cells: keys.count) else { return nil }
    exposure = (request, surfaces)
    return keys.count
  }

  struct Decision: Sendable {
    let outcome: ModelDiagnostics.Outcome
    var hits: [ScanSurface] = []
  }

  mutating func evaluate(_ frame: CaptureFrame?, edge: Double?) -> Decision {
    guard let (request, surfaces) = exposure, let frame else { return Decision(outcome: .captureError) }
    guard frame.trackingState == "normal", let camera = MeshPose(frame: frame) else {
      return Decision(outcome: .tracking)
    }
    let k = frame.intrinsics.map(Float.init)
    guard frame.imageWidth >= 4000, k.count == 9 else { return Decision(outcome: .resolution) }
    guard (frame.exposureDurationS ?? 0) > 0 else { return Decision(outcome: .exposure) }
    guard let edge else { return Decision(outcome: .texture) }
    guard Float(edge) < coverage.rule.blurLimitPixels else { return Decision(outcome: .blur) }
    var hits: [ScanSurface] = []
    var keys = Set<SIMD3<Int32>>()
    for hit in surfaces {
      guard let (point, normal) = world(hit) else { continue }
      let p = camera.local(point)
      guard p.z < 0 else { continue }
      let u = k[2] - k[0] * p.x / p.z, v = k[5] + k[4] * p.y / p.z
      guard u >= 0, v >= 0, u < Float(frame.imageWidth), v < Float(frame.imageHeight),
        coverage.still(point: point, normal: normal, camera: camera.origin, time: frame.timestamp,
          focalPixels: min(k[0], k[4]), blurPixels: Float(edge), commit: false) else { continue }
      if keys.insert(coverage.rule.key(point)).inserted { hits.append(hit) }
    }
    guard request.manual || hits.count >= gate.minimumCells else { return Decision(outcome: .novelty) }
    return Decision(outcome: .accepted, hits: hits)
  }

  mutating func complete(_ decision: Decision, frame: CaptureFrame?, edge: Double?,
    written: Bool, errorCode: Int? = nil) -> StillResult
  {
    defer { exposure = nil }
    var result = StillResult(frame: frame, edgePixels: edge, errorCode: errorCode,
      outcome: decision.outcome, gained: 0)
    guard pending, decision.outcome == .accepted, let frame, let edge,
      let camera = MeshPose(frame: frame) else { return result }
    guard written else { result.outcome = .writer; return result }
    for hit in decision.hits {
      guard let (point, normal) = world(hit) else { continue }
      if coverage.still(point: point, normal: normal, camera: camera.origin,
        time: frame.timestamp, focalPixels: Float(min(frame.intrinsics[0], frame.intrinsics[4])),
        blurPixels: Float(edge), commit: true, anchor: hit.anchor) { result.gained += 1 }
    }
    return result
  }
}
