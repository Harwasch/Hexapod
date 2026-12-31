import Foundation

/// Assumed simulation contract, separate from stick braking. See Hold.md.
/// A delayed cancellation of k*U makes the gust displacement a sliding
/// integral of low-pass filtered air speed. Take both endpoints at their
/// extremes, including an unseen reversal and a doubled response delay.
package enum StationHold {
  package static let response = 0.35
  package static let authority = 6.0
  package static let floor = 0.06
  package static let restoration = 0.15

  static func excursion(residual: Double, delay: Double = 2 * response,
    available: Double = authority / 2) -> Double {
    guard residual.isFinite, residual >= 0, delay.isFinite, delay >= response,
      available.isFinite, available >= Draught.upper * Draught.reversal else { return .infinity }
    return Draught.reversal * delay + 2 * restoration * max(floor, residual)
  }
}

/// Never infer wind resistance from a quiet picture. This measures the
/// smaller, continuing trim only. Peak plus the larger error, without
/// averaging correlated observations down. Simulated dynamics bound the
/// position integral independently of this speed estimate.
struct HoldWitness: Sendable {
  typealias V = SIMD3<Double>
  private var start: Double?
  private var origin = V.zero
  private var lastCamera = -Double.infinity
  private var lastFC = -Double.infinity
  private var camera, fc: V?
  private var changedCamera = -Double.infinity, changedFC = -Double.infinity
  private var peak = 0.0
  private var fixed = -Double.infinity
  private(set) var bound: Double?
  private(set) var witnessed = false
  private(set) var freshPair = false
  private(set) var exceeded = false
  private(set) var neutralSince: Double?

  mutating func observe(now: Double, pose: PoseEstimate, motion: Double, controller: V?,
    eligible: Bool, neutral: Bool) {
    freshPair = false
    guard eligible, let v = pose.velocity, let u = controller, let p = pose.body?.position,
      now - min(pose.time, motion) <= 0.15, pose.time >= lastCamera, motion >= lastFC,
      pose.time - lastCamera <= 0.20 || camera == nil,
      motion - lastFC <= 0.20 || fc == nil,
      length(v - u) <= 3 * pose.velocityError, !neutral || length(v - u) <= 0.03 else {
      self = Self()
      return
    }
    // Fresh stamps alone do not make a frozen value live. Invalidate
    // evidence even if the other sensor is still reporting changes.
    if let camera, v != camera, pose.time > lastCamera { changedCamera = pose.time }
    if let fc, u != fc, motion > lastFC { changedFC = motion }
    if witnessed && now - min(changedCamera, changedFC) > 0.30 {
      self = Self()
      return
    }
    neutralSince = neutral ? neutralSince ?? now : nil
    let speed = max(length(u), length(v))
    let sample = speed + max(0.03, 3 * pose.velocityError)
    if let bound, neutral && sample > bound {
      self = Self()
      exceeded = true
      return
    }
    if now - fixed >= 4 || length(p - origin) > 0.5 || length(v - u) > 0.03 {
      if bound != nil {
        start = nil
        peak = 0
        bound = nil
      }
    }
    guard neutral else {
      // A moving stick is not a hover measurement. Keep only the
      // original estimate, never extend its lifetime by flying.
      lastCamera = pose.time
      lastFC = motion
      camera = v
      fc = u
      start = nil
      peak = 0
      return
    }
    guard sample < 0.45, speed <= 0.10 else { self = Self(); return }
    peak = max(peak, sample)
    guard pose.time > lastCamera, motion > lastFC else { return }
    freshPair = true
    camera = v
    fc = u
    lastCamera = pose.time
    lastFC = motion
    if bound != nil { return }
    if start == nil {
      origin = p
      start = now
    }
    guard length(p - origin) <= 0.10 else { self = Self(); return }
    if min(pose.time, motion) - (start ?? now) >= 1 && now - min(changedCamera, changedFC) <= 0.30 {
      witnessed = true
      fixed = now
      bound = max(StationHold.floor, peak)
    }
  }

  private func length(_ v: V) -> Double { sqrt((v * v).sum()) }
}

extension StationHold {
  typealias V = SIMD3<Double>

  /// A room can end at one wall. Require at least a metre of additional
  /// span on each axis in one continuous box containing the held sweep.
  /// Opposed jambs and any mapped opening remain closed.
  static func room(in space: any FreeSpace, at p: V, along u: V, distance: Double,
    sweep: V, held: V) -> Bool {
    if let map = space as? any DraughtSpace,
      map.crossesOpening(from: p, to: p + u * distance, halfExtents: held) { return false }
    let h = V(max(1.25, sweep.x + 0.5, held.x), held.y, max(1.25, sweep.z + 0.5, held.z))
    let dx = h.x - held.x, dz = h.z - held.z
    for x in [0, -dx, dx] {
      for z in [0, -dz, dz] {
        if space.freeTravel(from: p + V(x, 0, z), along: u, halfExtents: h,
          limit: distance) == distance { return true }
      }
    }
    return false
  }

  /// Cardinal retreat only. Measure horizontal square clearance at a fixed
  /// protected height. A square at p+d*u with half-width r+d contains all
  /// squares of radius r+s at p+s*u for 0...d. Check the entire final
  /// square, not a set of samples. The opposing face stays fixed.
  static func widening(in space: any FreeSpace, from p: V, along u: V, box: V,
    distance: Double) -> Bool {
    guard abs(u.x) == 1 || abs(u.z) == 1, u.y == 0, distance > 0 else { return false }
    func fits(_ centre: V, _ radius: Double) -> Bool {
      space.freeTravel(from: centre, along: u, halfExtents: V(radius, box.y, radius),
        limit: 0.001) == 0.001
    }
    var lo = max(box.x, box.z), hi = 2.0
    guard lo < hi, fits(p, lo), !fits(p, hi) else { return false }
    for _ in 0..<14 {
      let mid = (lo + hi) / 2
      if fits(p, mid) { lo = mid } else { hi = mid }
    }
    return fits(p + u * distance, lo + distance)
  }
}
