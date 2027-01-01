import Foundation

/// Spin coordinates, metres. Outline is x,z (optional repeated first point).
/// Omitting both world-Y bounds gives a vertical column.
public struct AreaProposal: Sendable, Equatable, Codable, Identifiable {
  public enum Source: String, Codable, Sendable {
    case scan, parcel, building, plan, spin, drawn, walked, found
  }
  public let id, name: String
  public let source: Source
  public let outline: [SIMD2<Double>]
  public let error: Double
  public let floor, ceiling: Double?

  public init(id: String, name: String, source: Source, outline: [SIMD2<Double>],
    error: Double, floor: Double? = nil, ceiling: Double? = nil)
  {
    (self.id, self.name, self.source, self.outline) = (id, name, source, outline)
    (self.error, self.floor, self.ceiling) = (error, floor, ceiling)
  }

  public var isValid: Bool {
    guard !id.isEmpty, error.isFinite, error >= 0, (floor == nil) == (ceiling == nil),
      abs(floor ?? 0) <= 1e6, abs(ceiling ?? 0) <= 1e6,
      (floor ?? 0) < (ceiling ?? 1), (3...513).contains(outline.count)
    else { return false }
    let p = ring
    guard (3...512).contains(p.count), p.allSatisfy({ abs($0.x) <= 1e6 && abs($0.y) <= 1e6 })
    else { return false }
    var twiceArea = 0.0
    for i in p.indices {
      let a = p[i], b = p[(i + 1) % p.count], c = p[(i + 2) % p.count]
      guard length(a - b) > epsilon else { return false }
      if abs(cross(a, b, c)) <= epsilon && ((a - b) * (c - b)).sum() >= 0 { return false }
      twiceArea += cross(p[0], a, b)
      for j in p.indices.dropFirst(i + 2) where i != 0 || j != p.count - 1 {
        if intersects(a, b, p[j], p[(j + 1) % p.count]) { return false }
      }
    }
    return abs(twiceArea) > epsilon
  }

  fileprivate var ring: ArraySlice<SIMD2<Double>> {
    outline.dropLast(outline.first == outline.last ? 1 : 0)
  }

  /// Call on the CURRENT proposal with the frozen preview the person actually saw.
  public func confirmedByPersonPress(shown: AreaProposal, at time: Double) -> Area? {
    guard self == shown, isValid, time.isFinite, time >= 0 else { return nil }
    return Area(self, at: time)
  }
}

/// Local persistence only. Guide wire data uses AreaProposal. Keep the displayed value alongside
/// the record so editing geometry, uncertainty or identity in a saved mission breaks confirmation.
public struct Area: Sendable, Equatable, Codable, Identifiable {
  public let proposal: AreaProposal
  private let shown: AreaProposal?
  public let confirmedAt: Double?
  public var id: String { proposal.id }
  public var name: String { proposal.name }
  public var source: AreaProposal.Source { proposal.source }
  public var outline: [SIMD2<Double>] { proposal.outline }
  public var error: Double { proposal.error }
  public var floor: Double? { proposal.floor }
  public var ceiling: Double? { proposal.ceiling }

  public init(_ proposal: AreaProposal) {
    self.proposal = proposal
    shown = nil
    confirmedAt = nil
  }

  fileprivate init(_ proposal: AreaProposal, at time: Double) {
    self.proposal = proposal
    shown = proposal
    confirmedAt = time
  }

  private enum CodingKeys: CodingKey { case proposal, shown, confirmedAt }

  public init(from decoder: Decoder) throws {
    let data = try decoder.container(keyedBy: CodingKeys.self)
    let value = try data.decode(AreaProposal.self, forKey: .proposal)
    if let preview = try data.decodeIfPresent(AreaProposal.self, forKey: .shown),
      let time = try data.decodeIfPresent(Double.self, forKey: .confirmedAt),
      let confirmed = value.confirmedByPersonPress(shown: preview, at: time)
    {
      self = confirmed
    } else {
      self.init(value)
    }
  }
}

public struct Mission: Sendable, Equatable, Codable {
  public enum Detail: String, Sendable, Codable { case overview, standard, fine }
  public let scan, mayFly, avoid: [Area]
  public let launches: [SIMD3<Double>]
  public let detail: Detail
  /// Absolute world Y, metres, including the top of the airframe.
  public let heightLimit: Double
  public let order: [String]

  public init(scan: [Area], mayFly: [Area], avoid: [Area] = [], launches: [SIMD3<Double>] = [],
    detail: Detail = .standard, heightLimit: Double, order: [String] = [])
  {
    (self.scan, self.mayFly, self.avoid, self.launches) = (scan, mayFly, avoid, launches)
    (self.detail, self.heightLimit, self.order) = (detail, heightLimit, order)
  }

  public var isConfirmed: Bool {
    !scan.isEmpty && !mayFly.isEmpty && abs(heightLimit) <= 1e6
      && scan.allSatisfy { $0.confirmedAt != nil } && mayFly.allSatisfy { $0.confirmedAt != nil }
      && avoid.allSatisfy { $0.confirmedAt != nil } && launches.allSatisfy(finitePoint)
  }

  public func allows(_ position: SIMD3<Double>, halfExtents: SIMD3<Double>) -> Bool {
    allows(from: position, to: position, halfExtents: halfExtents)
  }

  /// Entire sweep must fit in a single permission. Horizontal circumradius covers all yaw angles.
  /// Include pose uncertainty and other margins in halfExtents. Boundary contact is closed.
  public func allows(from start: SIMD3<Double>, to end: SIMD3<Double>,
    halfExtents h: SIMD3<Double>) -> Bool
  {
    guard isConfirmed, finitePoint(start), finitePoint(end), finitePoint(h),
      h.x >= 0, h.y >= 0, h.z >= 0, max(start.y, end.y) + h.y + epsilon < heightLimit
    else { return false }
    let a = Point(start.x, start.z), b = Point(end.x, end.z)
    let radius = length(Point(h.x, h.z)) + epsilon
    func clears(_ area: Area, inside: Bool) -> Bool {
      let lo = min(start.y, end.y) - h.y - area.error - epsilon
      let hi = max(start.y, end.y) + h.y + area.error + epsilon
      if let floor = area.floor, let ceiling = area.ceiling {
        if inside && (lo <= floor || hi >= ceiling) { return false }
        if !inside && (hi < floor || lo > ceiling) { return true }
      }
      let ring = area.proposal.ring
      var within = false
      for i in ring.indices {
        let c = ring[i], d = ring[(i + 1) % ring.count]
        if intersects(a, b, c, d)
          || min(distance(a, c, d), distance(b, c, d), distance(c, a, b), distance(d, a, b))
            <= radius + area.error { return false }
        if (c.y > a.y) != (d.y > a.y), (cross(c, d, a) > 0) == (d.y > c.y) {
          within.toggle()
        }
      }
      return within == inside
    }
    return mayFly.contains { clears($0, inside: true) } && avoid.allSatisfy { clears($0, inside: false) }
  }
}

private typealias Point = SIMD2<Double>
// Conservative arithmetic buffer for bounded spin coordinates, in metres.
private let epsilon = 1e-7
private func finitePoint(_ p: SIMD3<Double>) -> Bool {
  abs(p.x) <= 1e6 && abs(p.y) <= 1e6 && abs(p.z) <= 1e6
}
private func length(_ v: Point) -> Double { (v * v).sum().squareRoot() }
private func cross(_ a: Point, _ b: Point, _ c: Point) -> Double {
  (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
}
private func distance(_ p: Point, _ a: Point, _ b: Point) -> Double {
  let v = b - a, n = (v * v).sum()
  guard n > 0 else { return length(p - a) }
  return length(p - (a + v * min(1, max(0, ((p - a) * v).sum() / n))))
}
private func intersects(_ a: Point, _ b: Point, _ c: Point, _ d: Point) -> Bool {
  for i in 0..<2 {
    if max(a[i], b[i]) < min(c[i], d[i]) || max(c[i], d[i]) < min(a[i], b[i]) { return false }
  }
  func straddles(_ a: Point, _ b: Point, _ c: Point, _ d: Point) -> Bool {
    let x = cross(a, b, c), y = cross(a, b, d)
    return abs(x) <= epsilon || abs(y) <= epsilon || (x > 0) != (y > 0)
  }
  return straddles(a, b, c, d) && straddles(c, d, a, b)
}

public struct FoundArea: Sendable, Equatable, Codable, Identifiable {
  public enum Kind: String, Sendable, Codable { case room, level, building, ground, doorway, gate, gap }
  public let area: AreaProposal
  public let kind: Kind
  /// `batteryPercent` is for a flight to this area alone. `travelPercent` is the part of it that is
  /// the way there and back, which areas next to each other share.
  public let coverage, batteryPercent, travelPercent: Double
  public var id: String { area.id }
  public init(area: AreaProposal, kind: Kind, coverage: Double, batteryPercent: Double,
    travelPercent: Double = 0)
  {
    (self.area, self.kind, self.coverage) = (area, kind, coverage)
    (self.batteryPercent, self.travelPercent) = (batteryPercent, travelPercent)
  }
}

public enum MissionEvent: Sendable, Equatable, Codable {
  public enum Obstacle: String, Sendable, Codable { case closedDoor, glass, dark }
  case adjacent(String), finished(String), stalled(String), blocked(String, Obstacle)
  case batteryShort, spoken(String)
}

public struct MissionQuestion: Sendable, Equatable, Codable, Identifiable {
  public let id: String
  public let target: FoundArea
  public let askedAt: Double
  public let pictureID: String?
  public var text: String { "Scan this area too?" }
  public init(id: String, target: FoundArea, askedAt: Double, pictureID: String? = nil) {
    (self.id, self.target, self.askedAt, self.pictureID) = (id, target, askedAt, pictureID)
  }
}

public struct MissionAnswer: Sendable, Equatable, Codable {
  public enum Choice: String, Sendable, Codable { case scan, notNow, dontAsk }
  public let questionID: String
  public let choice: Choice
  public init(questionID: String, choice: Choice) {
    (self.questionID, self.choice) = (questionID, choice)
  }
}
