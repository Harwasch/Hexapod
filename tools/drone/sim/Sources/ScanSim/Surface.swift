import DroneKit
import DroneSimulated
import Foundation

typealias P = SIMD3<Double>
extension P {
  var norm: Double { sqrt((self * self).sum()) }
  func cross(_ p: Self) -> Self { .init(y * p.z - z * p.y, z * p.x - x * p.z, x * p.y - y * p.x) }
}

extension Pose {
  func rotate(_ v: P) -> P {
    let r = P(rotation.x, rotation.y, rotation.z)
    return v + 2 * r.cross(rotation.w * v + r.cross(v))
  }
}

/// Independent area quadrature over analytic surfaces. Neither estimated
/// pose nor map, visited stations or explorer coverage enter this score.
struct Surface {
  struct Patch {
    var centre, normal: P
    var area: Double
    var first: P?
    func visible(_ camera: P, _ boxes: [SimBox]) -> P? {
      let d = camera - centre
      let length = d.norm
      guard length >= 0.35, length <= 5, (d * normal).sum() > 0.15 * length else { return nil }
      let direction = d / length
      if let first, (first * direction).sum() > cos(15 * .pi / 180) { return nil }
      if boxes.contains(where: { $0.intersects(from: centre + normal * 0.00001, to: camera) }) {
        return nil
      }
      return direction
    }
  }
  var remaining = [Patch]()
  var area = 0.0, seen = 0.0
  var coverage: Double { area > 0 ? seen / area : 0 }

  /// 6-connected poses reachable from launch with yaw clearance plus 8 cm.
  static func flood(_ world: SimulatedWorld) -> [P] {
    let bounds = world.space.outline
    let h = SimulatedWorld.profile.halfExtents
    let r = hypot(h.x, h.z) + 0.08
    let box = P(r, h.y + 0.08, r)
    let origin = P(0, 1.26, 0)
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
            !world.boxes.contains(where: { $0.intersects(from: point(k), to: p, halfExtents: box) })
          else { continue }
          nodes.append(next)
          seen.insert(next)
        }
      }
    }
    return nodes.map(point)
  }

  init(_ world: SimulatedWorld) {
    let poses = Self.flood(world)
    for box in world.boxes {
      let size = box.high - box.low
      for i in 0..<3 {
        let a = (i + 1) % 3
        let b = (i + 2) % 3
        let m = Int(ceil(size[a] / 0.20))
        let n = Int(ceil(size[b] / 0.20))
        for sign in [-1.0, 1.0] {
          var normal = P.zero
          normal[i] = sign
          var p = box.low
          if sign > 0 { p[i] = box.high[i] }
          for j in 0..<m {
            p[a] = box.low[a] + (Double(j) + 0.5) * size[a] / Double(m)
            for k in 0..<n {
              p[b] = box.low[b] + (Double(k) + 0.5) * size[b] / Double(n)
              var patch = Patch(centre: p, normal: normal, area: size[a] * size[b] / Double(m * n))
              for candidate in poses {
                guard let ray = patch.visible(candidate, world.boxes) else { continue }
                if patch.first != nil {
                  patch.first = nil
                  remaining.append(patch)
                  area += patch.area
                  break
                }
                patch.first = ray
              }
            }
          }
        }
      }
    }
  }

  mutating func observe(_ e: Exposure) {
    let camera = e.camera
    let lens = SimulatedWorld.lens
    let right = camera.rotate(.init(1, 0, 0))
    let up = camera.rotate(.init(0, 1, 0))
    let forward = camera.rotate(.init(0, 0, -1))
    for i in remaining.indices.reversed() {
      let delta = remaining[i].centre - camera.position
      let depth = (forward * delta).sum()
      guard abs((right * delta).sum()) * lens.fx < depth * 0.5,
        abs((up * delta).sum()) * lens.fy < depth * 0.5,
        let ray = remaining[i].visible(camera.position, e.world.boxes)
      else { continue }
      if remaining[i].first == nil {
        remaining[i].first = ray
      } else {
        seen += remaining[i].area
        remaining.swapAt(i, remaining.count - 1)
        remaining.removeLast()
      }
    }
  }
}
