import DroneKit
import Foundation

/// Ask for quiet flight. Only FlightGuard owns the samples, their
/// validity and the decision to change the local wind allowance.
struct AirSurvey {
  static let duration = 21.0  // 16 independent seconds plus settling and delivery delay
  private var began: Double?
  private var quiet: Double?
  private var last: Double?
  private var spot: Point?
  private(set) var finished = false
  private(set) var seconds = 0.0

  /// Rank nearby stations by the largest fully observed cube. Ties
  /// favour staying still. Never leave the pad on a one-way proof.
  static func station(from p: Point, box: Point, map: Volume) -> Point? {
    guard p.sane, box.sane, box.min() > 0, box.max() < 2, map.fits(p, box) else { return nil }
    var best = p
    var radius = box.max()
    for offset in [Key(0, 0, 0)] + Key.neighbours {
      let q = p + Point(Double(offset.x), Double(offset.y), Double(offset.z)) * Key.size
      guard map.clear(p, q, box), map.clear(q, p, box) else { continue }
      while radius < 1.6 && map.fits(q, Point(repeating: radius + Key.size)) {
        radius += Key.size
        best = q
      }
    }
    return best
  }

  mutating func stop() { finished = true }

  mutating func request(at p: Point, box: Point, map: Volume, now: Double, measured: Bool)
    -> FlightWish?
  {
    guard !finished, now.isFinite, now >= (last ?? now), p.sane, box.sane,
      box.min() > 0, box.max() < 2
    else {
      finished = true
      return nil
    }
    if began == nil {
      began = now
      spot = Self.station(from: p, box: box, map: map)
    }
    guard let began, let spot, now - began < Self.duration + 3, map.fits(p, box) else {
      finished = true
      return nil
    }
    let d = spot - p
    guard map.fits(spot, box), map.clear(p, spot, box), map.clear(spot, p, box)
    else {
      stop()
      return nil
    }
    if quiet == nil, d.length > 0.035, now - began < 3 {
      return .init(phase: .explore, velocity: d * min(1.5, 0.16 / d.length))
    }
    quiet = quiet ?? now
    if let last { seconds += min(0.2, now - last) }
    last = now
    let elapsed = now - (quiet ?? now)
    if elapsed >= Self.duration || (measured && elapsed >= 16) {
      finished = true
      return nil
    }
    return .init(phase: .hover)
  }
}
