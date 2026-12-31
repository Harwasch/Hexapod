import Foundation

/// A local estimate of typical residual speed. Never an upper bound on the
/// next gust. The independent full-wind emergency envelope remains mandatory.
struct HoverAir: Sendable {
  private var origin: SIMD3<Double>?
  private var initialMap: (any FreeSpace)?
  private var station: SIMD3<Double>?
  private var started = 0.0
  private var lastPose = -Double.infinity
  private var lastMotion = -Double.infinity
  private var peak = 0.0
  private var sum = 0.0
  private var blocks = 0
  private var attempts = 0.0
  private var fixedAt = -Double.infinity
  private(set) var bound: Double?

  mutating func reset() {
    let count = attempts
    self = Self()
    attempts = count
  }

  mutating func observe(position: SIMD3<Double>, poseAt: Double, motionAt: Double,
    now: Double, hovering: Bool, speed: Double, error: Double, direction: SIMD3<Double> = .zero,
    map: (any FreeSpace)? = nil, footprint: SIMD3<Double> = .zero)
  {
    let sample = speed + max(error, 0.03) // assumed controller error, never average the sensors
    guard sample.isFinite, sample < 0.45, speed >= 0, error.isFinite, error >= 0,
      now - min(poseAt, motionAt) <= 0.15, max(poseAt, motionAt) <= now,
      poseAt >= lastPose, motionAt >= lastMotion else { reset(); return }
    if let origin {
      let delta = position - origin
      guard (delta * delta).sum() <= 0.5 * 0.5,
        poseAt - lastPose <= 0.2, motionAt - lastMotion <= 0.2 else { reset(); return }
    }
    if let bound {
      guard now - fixedAt < 4, sample <= bound else { reset(); return }
      // A passage uses a near-side reading in line with the opening.
      // Never carry an estimate around a corner or across a side step.
      if let station, direction != .zero {
        let delta = position - station
        let along = (delta * direction).sum()
        let off = delta - direction * along
        guard along >= -0.03, (off * off).sum() <= 0.05 * 0.05 else { reset(); return }
        // A newly opened door cannot inherit a reading taken while it
        // was closed. Prove a metre along the passage in both snapshots.
        guard let initialMap, let map, let origin,
          initialMap.freeTravel(from: origin, along: direction, halfExtents: footprint, limit: 1) == 1,
          map.freeTravel(from: station, along: direction, halfExtents: footprint, limit: 1) == 1
        else { reset(); return }
      }
      lastPose = poseAt
      lastMotion = motionAt
      return
    }
    guard hovering, speed <= 0.03 else { reset(); return }
    if origin == nil {
      initialMap = map
      origin = position
      started = now
      attempts += 1
    }
    if let origin {
      let drift = position - origin
      guard (drift * drift).sum() <= 0.05 * 0.05 else { reset(); return }
    }
    peak = max(peak, sample)
    // Repeated ticks can raise the maximum but cannot complete a block.
    guard poseAt > lastPose, motionAt > lastMotion else { return }
    lastPose = poseAt
    lastMotion = motionAt
    guard min(poseAt, motionAt) - started >= 1 else { return }
    blocks += 1
    sum += peak
    peak = 0
    started = now
    guard blocks == 16 else { return }

    // One-sided Hoeffding for bounded [0, 0.45] martingale differences
    // (conditional range width 0.45). Bounds the average conditional mean
    // of the clipped block maxima, even with correlated samples. Spend a
    // total alpha of 0.05 across ALL starts in the sortie, including aborts.
    let alpha = 0.05 / (attempts * (attempts + 1))
    let upper = sum / 16 + 0.45 * sqrt(log(1 / alpha) / 32)
    let estimate = max(0.20, upper) // assumed floor, m/s
    guard estimate < 0.45, sample <= estimate else { reset(); return }
    station = position
    bound = estimate
    fixedAt = now
  }
}
