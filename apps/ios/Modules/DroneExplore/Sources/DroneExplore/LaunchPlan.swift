import DroneKit
import Foundation

/// A staging recommendation. Resolve line of sight on site before using
/// a launch. A plan never grants permission to take off or cross a gap.
public struct LaunchPlan: Sendable, Equatable {
  public struct Section: Sendable, Equatable {
    public let launch: SIMD3<Double>
    public var areas: [String]
    public var stations: [SIMD3<Double>]
    public var seconds: Double
  }

  public var batteries: [Section] = []
  public var unserved: [SIMD3<Double>] = []

  /// Sample the requested surfaces' horizontal extent. Each preview station
  /// pays for its own return to launch. The explorer replaces this straight-line
  /// estimate with observed detours and a fresh budget in flight.
  public init(
    mission m: Mission, profile: DroneProfile, sightRadius: Double,
    visible: (SIMD3<Double>, SIMD3<Double>) -> Bool
  ) throws {
    guard m.isConfirmed, !m.launches.isEmpty, m.launches.allSatisfy({ $0.sane }),
      sightRadius.isFinite, sightRadius > 0,
      profile.halfExtents.sane, profile.halfExtents.min() > 0,
      profile.flightSeconds.isFinite, profile.flightSeconds > 0
    else { throw DroneFailure.refused("Launch limits") }
    let parcel = m.parcelBoundary
    let capacity = profile.flightSeconds - max(15, 0.2 * profile.flightSeconds)
    let step = m.detail == .fine ? 1.6 : m.detail == .overview ? 3.6 : 2.6
    let margin = profile.halfExtents + Point(repeating: 0.13)
    let areas = m.scan.sorted {
      (m.order.firstIndex(of: $0.id) ?? Int.max) < (m.order.firstIndex(of: $1.id) ?? Int.max)
    }
    var count = 0
    for area in areas {
      let x = area.outline.map(\.x)
      let z = area.outline.map(\.y)
      let nx = max(1, Int(ceil((x.max()! - x.min()!) / step)))
      let nz = max(1, Int(ceil((z.max()! - z.min()!) / step)))
      count += nx * nz
      guard count <= 100_000 else { throw DroneFailure.refused("Split preview") }
      for j in 0..<nz {
        for i in 0..<nx {
          let u = Double(j.isMultiple(of: 2) ? i : nx - i - 1)
          let px = x.min()! + (u + 0.5) * (x.max()! - x.min()!) / Double(nx)
          let pz = z.min()! + (Double(j) + 0.5) * (z.max()! - z.min()!) / Double(nz)
          var best: (Point, Point, Double)?
          let sample = Point(
            px, (area.floor ?? 0) + (area.ceiling.map { ($0 - (area.floor ?? 0)) * 0.5 } ?? 0), pz)
          guard area.includes(sample) else { continue }
          for launch in m.launches {
            let start = launch + Point(0, 1.2, 0)
            let end = Point(px, start.y, pz)
            let cost = 50 + 2 * FlightBudget.travel(from: start, path: [end])
            guard cost + 12 <= capacity, cost < (best?.2 ?? .infinity),
              (end - start).length <= sightRadius, visible(start, end),
              parcel?.allows(from: start, to: end, halfExtents: margin) != false,
              m.allows(from: start, to: end, halfExtents: margin)
            else { continue }
            best = (launch, end, cost)
          }
          guard let (launch, end, cost) = best else {
            unserved.append(sample)
            continue
          }
          let index = batteries.lastIndex { $0.launch == launch && $0.seconds + cost <= capacity }
          if index == nil {
            batteries.append(Section(launch: launch, areas: [], stations: [], seconds: 12))
          }
          let slot = index ?? batteries.count - 1
          batteries[slot].seconds += cost
          batteries[slot].stations.append(end)
          if !batteries[slot].areas.contains(area.id) { batteries[slot].areas.append(area.id) }
        }
      }
    }
  }
}
