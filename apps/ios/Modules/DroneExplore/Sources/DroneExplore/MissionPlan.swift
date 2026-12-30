import DroneKit
import Foundation

struct MissionPlan: Sendable {
  let mission: Mission
  let ceiling: Double

  init(_ mission: Mission, aircraft: Double, legal: Double) throws {
    guard mission.isConfirmed, aircraft.isFinite, legal.isFinite,
      mission.launches.allSatisfy({ $0.sane }),
      Set(mission.scan.map(\.id)).count == mission.scan.count,
      mission.order.allSatisfy({ id in mission.scan.contains { $0.id == id } })
    else { throw DroneFailure.refused("Unconfirmed mission") }
    self.mission = mission
    ceiling = min(aircraft, legal, mission.heightLimit)
  }

  func accepts(_ p: Point) -> Bool {
    (mission.launches.isEmpty || mission.launches.contains { ($0 - p).length < 0.05 })
      && p.y + 1.5 < ceiling && mission.allows(p, halfExtents: .zero)
  }
}

extension Area {
  func includes(_ p: Point) -> Bool {
    guard p.y >= (floor ?? -.infinity) + error, p.y <= (ceiling ?? .infinity) - error
    else { return false }
    return ScanSpace(outline: outline, floor: 0, ceiling: 0, throughDoorways: true)
      .allows(p.flat, margin: error)
  }
}

extension Volume {
  func scans(_ p: Point) -> Bool {
    mission?.scan.contains { $0.includes(p) } ?? true
  }
}
