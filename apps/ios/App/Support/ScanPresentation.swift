import Capture
import Foundation

/// One stage at a time. Never count a stage as an equal fraction of a job,
/// and never turn an absent measurement into a progress estimate.
extension BuildStatus {
  var line: PlaceStatus {
    if failed { return PlaceStatus("Failed") }
    if label.hasPrefix("Paused") || label == "Upload paused" { return PlaceStatus("Paused", fraction) }
    if label.hasPrefix("Waiting") { return PlaceStatus("Waiting", fraction) }
    if label == "Preparing" || label == "Restarting" { return PlaceStatus(label) }
    switch stage {
    case .upload: return PlaceStatus("Uploading", fraction)
    case .align: return PlaceStatus("Aligning", fraction)
    case .first, .final: return PlaceStatus("Building", fraction)
    case .ready: return PlaceStatus("Ready", fraction)
    }
  }
}

enum ScanReadout {
  static func canImprove(scene: UUID?, networked: Bool, ready: Bool, failed: Bool) -> Bool {
    scene != nil && networked && ready && !failed
  }

  static func coverage(_ value: Double, measured: Bool) -> Int? {
    guard measured, value.isFinite, (0...1).contains(value) else { return nil }
    return Int(value * 100)
  }

  static func warnings(motion: String?, trackingLost: Bool, hot: Bool,
    exposure: CaptureExposure?, fps: Int?, remaining: Int64?) -> [String] {
    var values = [String]()
    if let remaining, remaining >= 0, remaining < 512 << 20 { values.append("Low storage") }
    if hot { values.append("Too hot") }
    if trackingLost { values.append("Tracking lost") }
    // One frame interval is the longest integration at the session's
    // configured cadence. Allow 2% for readings just short of that interval.
    if let fps, fps > 0, let iso = exposure?.iso, let shutter = exposure?.durationS,
      iso.isFinite, shutter.isFinite, iso >= ExposurePlan.noiseCeilingISO,
      shutter >= 0.98 / Double(fps) { values.append("Too dark") }
    if let motion { values.append(motion) }
    return values
  }
}

/// A small, fixed-angle view of measured world points. Keep a bounded set of
/// occupied cells for this recording only. No frames, depth maps or camera
/// images are retained. Coordinates are in metres.
struct ScanFootprint {
  private var points: [SIMD3<Int>: SIMD3<Float>] = [:]
  static let limit = 1500

  mutating func observe(_ samples: [SIMD3<Float>]) {
    let step = max(1, (samples.count + 499) / 500)
    for i in stride(from: 0, to: samples.count, by: step) {
      let p = samples[i]
      guard abs(p.x) < 1000, abs(p.y) < 1000, abs(p.z) < 1000 else { continue }
      let key = SIMD3(Int(floor(p.x * 10)), Int(floor(p.y * 10)), Int(floor(p.z * 10)))
      if points.count == Self.limit, points[key] == nil, let first = points.keys.first {
        points.removeValue(forKey: first)
      }
      points[key] = p
    }
  }

  /// Fit the oblique projection without changing its aspect ratio. z shades
  /// nearer surfaces. The inset stays empty until there are measured points.
  func projected() -> [SIMD3<Float>] {
    guard !points.isEmpty else { return [] }
    var low = SIMD2<Float>(repeating: .infinity), high = -low
    var result = [SIMD3<Float>]()
    for p in points.values {
      let x = 0.8 * p.x - 0.6 * p.z
      let z = 0.6 * p.x + 0.8 * p.z
      let y = 0.5 * z - 0.866 * p.y
      low.x = min(low.x, x)
      low.y = min(low.y, y)
      high.x = max(high.x, x)
      high.y = max(high.y, y)
      result.append(SIMD3(x, y, z))
    }
    let centre = (low + high) / 2
    let scale = max(1, high.x - low.x, high.y - low.y)
    return result.map { p in
      SIMD3(0.5 + (p.x - centre.x) / scale, 0.5 + (p.y - centre.y) / scale,
        min(1, max(0.3, 0.65 + p.z / scale * 0.25)))
    }
  }
}
