import DroneKit
import Foundation

extension DroneProfile {
  /// What the guard and the planner keep free around the body at the slowest approach, with good
  /// tracking and this drone's own allowance for wind. Ground without it can't be entered.
  public var clearance: Double {
    let pose = PoseEstimate(time: 0, state: .locked,
      body: Pose(position: .zero, rotation: [0, 0, 0, 1]), error: 0.02, confidence: 1)
    return max(0.2, 0.08 + pose.sweepBound(age: 0.16, speed: 0.1, braking: fullStick?.braking ?? 0,
      wind: wind))
  }
}

/// Ground beyond every confirmed outline. A person may be asked about it, and nothing here can
/// grant it: only a press on the flight guard's own preview does.
extension Mission {
  /// The air the guard keeps around the drone in ordinary flight: every heading, tilt, and the
  /// clearance. Too little here only gives a yes the guard then won't fly.
  static func swept(_ h: SIMD3<Double>, _ clearance: Double) -> SIMD3<Double> {
    let radius = hypot(h.x, h.z)
    return SIMD3(radius + clearance, h.y + 0.35 * radius + 0.02 + clearance, radius + clearance)
  }

  /// `property` holds the lines the phone knows of, whether or not this mission scans up to them.
  public func canPropose(_ target: AreaProposal, halfExtents h: SIMD3<Double>,
    clearance: Double = 0.2, property: [AreaProposal] = []) -> Bool
  {
    guard clearance.isFinite, h.x.isFinite, h.y.isFinite, h.z.isFinite, h.min() >= 0, h.max() <= 10
    else { return false }
    guard respectsLimits(target, property: property) else { return false }
    return mayFly.contains { joins(target, $0.proposal, box: Self.swept(h, clearance)) }
  }

  /// A visible opening need not fit the airframe. Asking still requires
  /// the same property, exclusion and height checks as proposing a route.
  func respectsLimits(_ target: AreaProposal, property: [AreaProposal]) -> Bool {
    guard isConfirmed, target.source == .found, target.isValid, let floor = target.floor,
      let ceiling = target.ceiling, ceiling <= heightLimit, property.allSatisfy(\.isValid)
    else { return false }
    for hole in avoid {
      let margin = target.error + hole.error
      if let low = hole.floor, let high = hole.ceiling,
        ceiling + margin < low || floor - margin > high { continue }
      if target.meets(hole.proposal, within: margin) { return false }
    }
    let lots = property + (mayFly + scan).filter { $0.source == .parcel }.map(\.proposal)
    return lots.isEmpty || lots.contains(where: { $0.encloses(target) })
  }

  /// The guard keeps the whole drone inside one outline at a time. So somewhere it must fit in both,
  /// or a yes would give it ground it can never reach.
  private func joins(_ target: AreaProposal, _ permission: AreaProposal, box: SIMD3<Double>) -> Bool {
    let edge = target.error + box.y
    let low = max((target.floor ?? 0) + edge, (permission.floor ?? -.infinity) + permission.error + box.y)
    let high = min((target.ceiling ?? 0) - edge, heightLimit - box.y,
      (permission.ceiling ?? .infinity) - permission.error - box.y)
    guard low < high else { return false }
    let a = target.bounds, b = permission.bounds
    let from = SIMD2(max(a.low.x, b.low.x), max(a.low.y, b.low.y))
    let size = SIMD2(min(a.high.x, b.high.x), min(a.high.y, b.high.y)) - from
    guard size.min() > 0 else { return false }
    let only = Mission(scan: scan, mayFly: mayFly.filter { $0.proposal == permission },
      avoid: avoid, heightLimit: heightLimit)
    let step = max(0.08, (size.x * size.y / 16_384).squareRoot())
    for i in 0...Int(size.x / step) {
      for j in 0...Int(size.y / step) {
        let p = from + SIMD2(Double(i), Double(j)) * step
        if target.contains(p), target.distance(to: p) > hypot(box.x, box.z) + target.error,
          only.allows([p.x, (low + high) / 2, p.y], halfExtents: box) { return true }
      }
    }
    return false
  }
}

extension AreaProposal {
  typealias Point = SIMD2<Double>
  var bounds: (low: Point, high: Point) {
    outline.reduce((outline[0], outline[0])) { b, p in
      (Point(min(b.0.x, p.x), min(b.0.y, p.y)), Point(max(b.1.x, p.x), max(b.1.y, p.y)))
    }
  }

  func contains(_ p: Point) -> Bool {
    var inside = false
    for i in outline.indices {
      let a = outline[i], b = outline[(i + 1) % outline.count]
      guard (a.y > p.y) != (b.y > p.y) else { continue }
      if p.x < (b.x - a.x) * (p.y - a.y) / (b.y - a.y) + a.x { inside.toggle() }
    }
    return inside
  }

  func distance(to p: Point) -> Double {
    var best = Double.infinity
    for i in outline.indices {
      let a = outline[i], v = outline[(i + 1) % outline.count] - a
      let n = (v * v).sum()
      let d = p - a - v * (n > 0 ? min(1, max(0, ((p - a) * v).sum() / n)) : 0)
      best = min(best, (d * d).sum())
    }
    return best.squareRoot()
  }

  private func crosses(_ other: AreaProposal) -> Bool {
    func side(_ p: Point, _ q: Point, _ r: Point) -> Double {
      (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)
    }
    for i in outline.indices {
      let a = outline[i], b = outline[(i + 1) % outline.count]
      for j in other.outline.indices {
        let c = other.outline[j], d = other.outline[(j + 1) % other.outline.count]
        if side(a, b, c) * side(a, b, d) < 0, side(c, d, a) * side(c, d, b) < 0 { return true }
      }
    }
    return false
  }

  /// Overlapping, one inside the other, or closer than `margin`. Corners decide the distance between
  /// two outlines that don't cross.
  func meets(_ other: AreaProposal, within margin: Double) -> Bool {
    outline.contains { other.contains($0) || other.distance(to: $0) <= margin }
      || other.outline.contains { contains($0) || distance(to: $0) <= margin }
      || crosses(other)
  }

  /// Different discovery paths may name the same patch differently.
  /// Adjacent rooms sharing only a wall are still separate questions.
  func overlapsInterior(of other: AreaProposal) -> Bool {
    func enters(_ a: AreaProposal, _ b: AreaProposal) -> Bool {
      for i in a.outline.indices {
        let p = a.outline[i], q = a.outline[(i + 1) % a.outline.count]
        for v in [p, (p + q) / 2] where b.contains(v) && b.distance(to: v) > 1e-6 {
          return true
        }
      }
      return false
    }
    return Set(outline) == Set(other.outline) || crosses(other)
      || enters(self, other) || enters(other, self)
  }

  func encloses(_ other: AreaProposal) -> Bool {
    let margin = error + other.error
    return other.outline.allSatisfy { contains($0) && distance(to: $0) > margin }
      && outline.allSatisfy { !other.contains($0) && other.distance(to: $0) > margin }
      && !crosses(other)
  }
}
