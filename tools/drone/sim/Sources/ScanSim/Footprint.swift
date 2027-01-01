import DroneKit
import DroneSimulated
import Foundation

/// Independent horizontal-area quadrature. Each cell's highest upward
/// face below the flight ceiling must be imaged at the requested GSD
/// from two angles. The full rectangle remains in the denominator.
struct Footprint {
  struct Cell {
    let p: P
    let n: P
    var coarse: P?
    var close: P?
    var counted = false
  }
  var buckets = [SIMD2<Int>: [Cell]]()
  var marks: [SIMD3<Float>]?
  let area: Double
  let total: Int
  var wide = 0, fine = 0
  var coarse: Double { Double(wide) / Double(total) }
  var close: Double { Double(fine) / Double(total) }

  init(_ world: SimulatedWorld) {
    let a = world.space.outline[0]
    let b = world.space.outline[2]
    let dx = b.x - a.x
    let dz = b.y - a.y
    area = dx * dz
    let nx = Int(ceil(dx / 0.3))
    let nz = Int(ceil(dz / 0.3))
    total = nx * nz
    let objects = world.boxes.dropFirst().filter {
      $0.finish != .wire && $0.high.y < world.space.ceiling
    }
    for i in 0..<nx {
      let x = a.x + dx * (Double(i) + 0.5) / Double(nx)
      let here = objects.filter { x >= $0.low.x && x <= $0.high.x }
      for j in 0..<nz {
        let z = a.y + dz * (Double(j) + 0.5) / Double(nz)
        var y = world.groundHeight(x: x)
        var n = P(-world.slope, 1, 0)
        for box in here where box.low.z <= z && z <= box.high.z && box.high.y > y {
          y = box.high.y
          n = P(0, 1, 0)
        }
        let p = P(x, y, z)
        buckets[Reachability.tile(p), default: []].append(Cell(p: p, n: n / n.norm))
      }
    }
  }

  static func gsd(ray: P, normal: P, focal: Double) -> Double {
    let dot = (ray * normal).sum()
    guard dot > 0, focal > 0, focal.isFinite else { return .infinity }
    return (ray * ray).sum() / (dot * focal)
  }

  mutating func observe(_ e: Exposure, accepted: (Cell, Double, Bool) -> Void = { _, _, _ in }) {
    guard !e.glare else { return }
    let q = e.camera
    let lens = SimulatedWorld.lens
    let right = q.rotate(P(1, 0, 0))
    let up = q.rotate(P(0, 1, 0))
    let front = q.rotate(P(0, 0, -1))
    let focal = 3840 * lens.fx
    let tile = Reachability.tile(q.position)
    let cosAngle = cos(15 * Double.pi / 180)
    let radius = focal * 0.01
    let objects = e.world.boxes.dropFirst().filter {
      $0.distance(from: q.position) <= radius + 0.01
    }
    let count = Int(ceil(radius / 5))
    for x in -count...count {
      for z in -count...count {
        let key = tile &+ SIMD2(x, z)
        guard var cells = buckets.removeValue(forKey: key) else { continue }
        for i in cells.indices.reversed() {
          let ray = q.position - cells[i].p
          let depth = -(front * ray).sum()
          guard depth > 0, abs((right * ray).sum()) * lens.fx < 0.5 * depth,
            abs((up * ray).sum()) * lens.fy < 0.5 * depth
          else { continue }
          let gsd = Self.gsd(ray: ray, normal: cells[i].n, focal: focal)
          let detailed = gsd <= 0.0025
          guard gsd <= 0.01, !cells[i].counted || detailed, ray.norm >= 0.35 else { continue }
          let u = ray / ray.norm
          let accept =
            !cells[i].counted && (cells[i].coarse.map { ($0 * u).sum() <= cosAngle } ?? true)
          let fineAccept = detailed && (cells[i].close.map { ($0 * u).sum() <= cosAngle } ?? true)
          guard accept || fineAccept else { continue }
          let from = cells[i].p + cells[i].n * 0.00001
          guard !objects.contains(where: { $0.intersects(from: from, to: q.position) }) else {
            continue
          }
          if accept {
            accepted(cells[i], depth, false)
            if cells[i].coarse == nil {
              cells[i].coarse = u
            } else {
              marks?.append(.init(Float(cells[i].p.x), Float(cells[i].p.z), Float(e.time)))
              wide += 1
              cells[i].counted = true
            }
          }
          if fineAccept {
            accepted(cells[i], depth, true)
            if cells[i].close == nil {
              cells[i].close = u
            } else {
              if !cells[i].counted {
                marks?.append(.init(Float(cells[i].p.x), Float(cells[i].p.z), Float(e.time)))
                wide += 1
              }
              fine += 1
              cells.swapAt(i, cells.count - 1)
              cells.removeLast()
            }
          }
        }
        if !cells.isEmpty { buckets[key] = cells }
      }
    }
  }
}
