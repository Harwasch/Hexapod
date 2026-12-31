import DroneKit
import Foundation

struct Support: Sendable {
  var sum = 0.0, count = 0
  var high = -Double.infinity, low = Double.infinity
  var error = 0.0
  let seen: Double
  var height: Double { sum / Double(count) }
  mutating func add(_ y: Double, sigma: Double) {
    count += 1
    sum += y
    high = max(y, high)
    low = min(y, low)
    error = max(error, sigma)
  }
}

extension Volume {
  var ceiling: Double? { min(space.ceiling, limit) }

  func speedLimit(at p: Point, along v: Point) -> Double {
    guard p.sane, abs(v.length - 1) < 1e-5 else { return 0 }
    if atlas != nil { return speedCap }
    if v.y > 0.99 { return 0.5 }
    let h = Point(repeating: 0.55)
    let clear = freeTravel(from: p, along: v, halfExtents: h, limit: 4)
    let range = (0...8).contains { weak.contains(Key(p + v * (Double($0) * 0.25))) }
    return range ? 0.32 : min(1.5, 0.5 + max(0, clear - 1.5) * 0.4)
  }

  func ground(at point: Flat) -> GroundEstimate? {
    let p = Point(point.x, 0, point.y)
    guard p.sane else { return nil }
    let key = Key(p)
    guard let c = support[key], let l = support[key + Key(-1, 0, 0)],
      let r = support[key + Key(1, 0, 0)], let a = support[key + Key(0, 0, -1)],
      let b = support[key + Key(0, 0, 1)]
    else { return nil }
    let slope = atan(hypot(l.height - r.height, b.height - a.height) / (2 * Key.size))
    let samples = [c, l, r, a, b]
    let error = samples.map { max($0.error, ($0.high - $0.low) / 2) }.max()!
    return .init(height: c.height, slope: slope, error: error, seenAt: samples.map(\.seen).min()!)
  }

  /// A landing observation is a downward range image. Require direct returns
  /// everywhere, reject depth discontinuities, and check the intervening map.
  func landingShaft(at p: Point, halfExtents h: Point) -> LandingShaft {
    checkShaft(at: p, halfExtents: h).shaft
  }

  func checkShaft(at p: Point, halfExtents h: Point) -> (shaft: LandingShaft, reason: String?) {
    guard p.sane, h.sane, h.min() >= 0, h.max() <= 2, fits(p, h, checkBelow: false)
    else { return (.unknown, "stationary box") }
    guard let plane = ground(at: p.flat) else { return (.unknown, "ground plane") }
    let lo = Key(p - h)
    let hi = Key(p + h)
    var oldest = plane.seenAt
    var top = -Double.infinity
    var bottom = Double.infinity
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        let col = Key(x, 0, z)
        guard let s = support[col], s.seen >= 0 else { return (.unknown, "missing range") }
        guard s.count >= 2 else { return (.unknown, "second range") }
        guard s.error <= 0.05 else { return (.unknown, "range error over 5 cm") }
        guard observation - s.seen <= 0.4 else { return (.unknown, "range older than 0.4 s") }
        guard let prior = terrain[col], abs(prior - s.height) <= 0.10,
          s.high - s.low <= 0.18
        else { return (.blocked, "ground discontinuity") }
        oldest = min(oldest, s.seen)
        top = max(top, s.height)
        bottom = min(bottom, s.height)
        let floor = Key(Point(0, s.height + 0.04, 0)).y
        guard floor < lo.y, hi.y - floor < 128 else { return (.unknown, "shaft height") }
        for y in (floor + 1)...hi.y {
          let k = Key(x, y, z)
          if state(k) == .solid { return (.blocked, "solid in shaft") }
          if !open(k, lifting: false) { return (.unknown, "unknown cell in shaft") }
        }
      }
    }
    guard plane.slope <= 0.14, top - bottom <= 0.10, oldest >= 0,
      permitted(p, Point(p.x, bottom, p.z), h)
    else { return (.blocked, "slope, relief or boundary") }
    return (.clear(surfaceHeight: plane.height, seenAt: oldest), nil)
  }

  func nearestLandingSpot(from p: Point, halfExtents h: Point) -> Point? {
    guard p.sane, h.sane, h.min() >= 0, h.max() <= 2 else { return nil }
    var best: Point?
    var distance = Double.infinity
    for col in recent {
      let q = Point(col.centre.x, p.y, col.centre.z)
      let d = (p - q).length
      guard d < distance, case .clear = landingShaft(at: q, halfExtents: h),
        clear(p, q, h)
      else { continue }
      best = q
      distance = d
    }
    return best
  }
}

extension Volume {
  /// Home is an airborne staging point. A change of altitude to inspect
  /// the pad does not require a trip back through the old cruise height.
  /// This only prices a proved route to the launch column. A descent
  /// always requires its own fresh shaft check.
  func padApproach(from p: Point, home: Point, box: Point) -> Point? {
    let above = Point(home.x, p.y, home.z)
    guard p.sane, home.sane, box.sane, box.min() > 0, box.max() < 2,
      (p - above).length <= 0.8, (0.65...2.2).contains(p.y - padHeight),
      pad.contains(Key(launch).column)
    else { return nil }
    if clear(p, above, box) { return above }
    // Home 1, 67.935 s. A new obstacle below the occupied prism
    // vetoed even its zero-length route. Already within the pad's
    // arrival radius, price a stationary inspection only. This point
    // cannot be used for translation or descent without a new sweep.
    guard (p - above).length < 0.10, fits(p, box, checkBelow: false) else { return nil }
    return p
  }
}
