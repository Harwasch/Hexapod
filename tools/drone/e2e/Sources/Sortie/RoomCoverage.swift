import DroneKit
import DroneSimulated
import Foundation

/// A second copy of the original scorer, restricted to the confirmed
/// outline's cell centres. It has no influence on the whole-home score.
struct RoomCoverage {
  struct RoomScore: Encodable {
    let scope: String
    let outline: [SIMD2<Double>]
    let cells, homeCells: Int
    let homeShare, coarse, close, visible, coarseCeiling, closeCeiling: Double
  }

  private struct RoomGeometry {
    let scope: String
    let outline: [SIMD2<Double>]
    let share: Double
    var cells = 0, visible = 0, coarse = 0, close = 0

    // Match the horizontal scorer. The ceiling allows arbitrary camera
    // orientation and any two reachable witnesses, in either order.
    mutating func count(_ cell: Footprint.Cell, from poses: [P], world: SimulatedWorld) {
      cells += 1
      var wide = [P]()
      var fine = [P]()
      var seen = false
      var paired = false
      let start = cell.p + cell.n * 0.00001
      let cosine = cos(15 * Double.pi / 180)
      for pose in poses {
        let ray = pose - cell.p
        guard ray.norm >= 0.35, (ray * cell.n).sum() > 0 else { continue }
        let gsd = Footprint.gsd(ray: ray, normal: cell.n, focal: 3840 * SimulatedWorld.lens.fx)
        if seen && gsd > (paired ? 0.0025 : 0.01) { continue }
        guard !world.boxes.dropFirst().contains(where: { $0.intersects(from: start, to: pose) })
        else { continue }
        if !seen {
          visible += 1
          seen = true
        }
        let u = ray / ray.norm
        if !paired && gsd <= 0.01 {
          if wide.contains(where: { ($0 * u).sum() <= cosine }) {
            coarse += 1
            paired = true
          }
          wide.append(u)
        }
        if gsd <= 0.0025 {
          if fine.contains(where: { ($0 * u).sum() <= cosine }) {
            close += 1
            return
          }
          fine.append(u)
        }
      }
    }
  }

  private let geometry: RoomGeometry
  private var clipped: Footprint
  mutating func observe(_ exposure: Exposure) { clipped.observe(exposure) }

  var score: RoomScore {
    let g = geometry
    func fraction(_ count: Int) -> Double { Double(count) / Double(g.cells) }
    return RoomScore(
      scope: g.scope, outline: g.outline, cells: g.cells, homeCells: clipped.total,
      homeShare: g.share, coarse: fraction(clipped.wide), close: fraction(clipped.fine),
      visible: fraction(g.visible), coarseCeiling: fraction(g.coarse),
      closeCeiling: fraction(g.close))
  }

  /// Freeze the initial target, even when a later door answer expands
  /// permission. A whole-lot run has a reference room, not a room-only press.
  init?(_ plan: Footprint, site: Site, mission: Mission) {
    guard site.world.home < 8, mission.isConfirmed, mission.scan.count == 1,
      let target = mission.scan.first
    else { return nil }
    let lot = target.outline == site.lot.outline
    let ring = lot ? site.startingRoom.outline : target.outline
    let scope =
      lot && ring != target.outline
      ? "start room in confirmed home"
      : (ring == site.startingRoom.outline ? "confirmed room" : "confirmed outline")
    var twice = 0.0
    for i in ring.indices {
      let a = ring[i]
      let b = ring[(i + 1) % ring.count]
      twice += a.x * b.y - a.y * b.x
    }
    var g = RoomGeometry(scope: scope, outline: ring, share: abs(twice) / (2 * plan.area))
    let poses = Self.flood(site.unoccupied, permission: mission)
    var clipped = plan
    for (key, cells) in plan.buckets {
      clipped.buckets[key] = cells.filter { cell in
        let p = cell.p
        var inside = false
        for j in ring.indices {
          let a = ring[j]
          let b = ring[(j + 1) % ring.count]
          if (a.y > p.z) != (b.y > p.z),
            p.x < a.x + (b.x - a.x) * (p.z - a.y) / (b.y - a.y)
          {
            inside.toggle()
          }
        }
        if inside { g.count(cell, from: poses, world: site.unoccupied) }
        return inside
      }
    }
    guard g.cells > 0 else { return nil }
    self.clipped = clipped
    geometry = g
  }

  /// 6-connected poses reachable from launch with yaw clearance plus 8 cm.
  static func flood(_ world: SimulatedWorld, permission: Mission) -> [P] {
    let bounds = world.space.outline
    let h = SimulatedWorld.profile.halfExtents
    let r = hypot(h.x, h.z) + 0.08
    let box = P(r, h.y + 0.08, r)
    let origin = world.launch.position + P(0, 1.2, 0)
    let hull = h + 0.08

    guard permission.allows(origin, halfExtents: hull),
      !world.boxes.dropFirst().contains(where: {
        $0.intersects(from: world.launch.position, to: origin, halfExtents: box)
      })
    else { return [] }
    var nodes = [SIMD3<Int>(repeating: 0)]
    var seen = Set(nodes)
    var i = 0
    func point(_ k: SIMD3<Int>) -> P { origin + P(k) * 0.4 }
    while i < nodes.count {
      let k = nodes[i]
      i += 1
      for axis in 0..<3 {
        for step in [-1, 1] {
          var next = k
          next[axis] += step
          let p = point(next)
          guard p.x >= bounds[0].x + r, p.z >= bounds[0].y + r,
            p.x <= bounds[2].x - r, p.z <= bounds[2].y - r,
            p.y > box.y, p.y < world.space.ceiling - box.y, !seen.contains(next),
            permission.allows(from: point(k), to: p, halfExtents: hull),
            !world.boxes.contains(where: { $0.intersects(from: point(k), to: p, halfExtents: box) })
          else { continue }
          nodes.append(next)
          seen.insert(next)
        }
      }
    }
    return nodes.map(point)
  }
}
