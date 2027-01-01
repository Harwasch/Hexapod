import DroneKit
import Foundation

/// Relative to the same frozen reference. Offset is the correction to
/// the tracked camera, so real motion between observations is allowed.
struct GroundMatch: Sendable {
  let time, error: Double
  let offset: SIMD3<Double>
  let angle, scale: Double

  func agrees(with other: Self) -> Bool {
    let d = offset - other.offset
    return time == other.time && (d * d).sum() <= pow(error + other.error, 2)
      && abs(angle - other.angle) <= Double.pi / 180 && abs(scale - other.scale) <= 0.01
  }
}

/// Consensus is a veto on a fresh LandingView. No union of old pictures
/// can manufacture a view of a square missing from the current picture.
struct LandingHistory: Sendable {
  struct Proof: Sendable {
    let since: Double?
    let twice: Int
    let vetoed: Bool
  }
  private struct Sample: Sendable {
    let time: Double
    let area: LandingSurface
    let pixels: [UInt8]
    let match: GroundMatch?
  }
  private var samples: [Sample] = []
  private var last = -Double.infinity
  private var veto = -Double.infinity

  mutating func record(_ frame: CameraFrame, now: Double, area: LandingSurface?,
    changed: Bool, required: Double? = nil, match: GroundMatch? = nil) -> Proof
  {
    let t = frame.time
    let empty = Proof(since: nil, twice: 0, vetoed: true)
    guard t.isFinite, now.isFinite, t > last, (0...0.15).contains(now - t) else {
      samples.removeAll()
      return empty
    }
    last = t
    samples.removeAll { now - $0.time > 1 }
    if changed {
      veto = t
      samples.removeAll()
    }
    guard let s = area, !changed else { return empty }
    let r = required ?? s.halfWidth
    guard r > 0, r <= s.halfWidth, !frame.luma.isEmpty,
      !samples.contains(where: { $0.pixels == frame.luma }) else { return empty }
    if let fit = match, let prior = samples.last?.match, !fit.agrees(with: prior) {
      samples.removeAll()
    }
    // Store distinct successful exposures during the veto too. The veto
    // still wins until its observation falls outside the one-second window.
    defer {
      samples.append(Sample(time: t, area: s, pixels: frame.luma, match: match))
      if samples.count > 12 { samples.removeFirst() }
    }
    guard now - veto > 1 else { return empty }
    var twice = 0
    var oldest = t
    // The live comparison covers the entire 8 x 8 grid. For each
    // closed cell require a second exposure covering both edges on
    // each axis. Earlier exposures can contribute different cells.
    for i in 0..<8 {
      for j in 0..<8 {
        let x = s.centre.x + (Double(i) - 3.5) * r / 4
        let z = s.centre.z + (Double(j) - 3.5) * r / 4
        for previous in samples.reversed() {
          if let fit = match {
            guard let old = previous.match, fit.agrees(with: old) else { continue }
          } else if previous.match != nil { continue }
          let p = previous.area
          let d = max(abs(x - p.centre.x), abs(z - p.centre.z))
          guard d + r / 8 <= p.halfWidth,
            abs(s.centre.y - p.centre.y) <= s.error + p.error else { continue }
          oldest = min(oldest, previous.time)
          twice += 1
          break
        }
      }
    }
    return Proof(since: twice == 64 ? oldest : nil, twice: twice, vetoed: false)
  }
}
