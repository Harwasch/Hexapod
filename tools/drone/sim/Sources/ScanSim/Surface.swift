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

  var wires = 0.0
  var buckets: [SIMD2<Int>: [Patch]] = [:]
  var remaining: [Patch] { buckets.values.flatMap { $0 } }

  // The home replay needs this same quadrature before legacy reachability.
  init(_ world: SimulatedWorld, allPatches: Bool = false) {
    let legacy = !allPatches && world.home < 8 ? Self.flood(world) : []
    let poses = !allPatches && legacy.isEmpty ? Reachability(world) : nil
    func reachable(_ patch: Patch) -> Bool {
      if let poses { return poses.reachable(patch) }
      var p = patch
      for candidate in legacy {
        guard let ray = p.visible(candidate, world.boxes) else { continue }
        if p.first != nil { return true }
        p.first = ray
      }
      return false
    }
    for (index, box) in world.boxes.enumerated() {
      if box.finish == .wire {
        wires += box.high.x - box.low.x
        continue
      }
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
              var centre = p
              var facing = normal
              var weight = size[a] * size[b] / Double(m * n)
              if index == 0 {
                guard i == 1, sign > 0 else { continue }
                centre.y = world.groundHeight(x: centre.x)
                facing = P(-world.slope, 1, 0)
                weight *= facing.norm
                facing /= facing.norm
              }
              let patch = Patch(centre: centre, normal: facing, area: weight)
              if allPatches || reachable(patch) {
                buckets[Reachability.tile(centre), default: []].append(patch)
                area += weight
              }
            }
          }
        }
      }
    }
  }

  mutating func observe(_ e: Exposure, accepted: (Patch, Double) -> Void = { _, _ in }) {
    let camera = e.camera
    let lens = SimulatedWorld.lens
    let right = camera.rotate(.init(1, 0, 0))
    let up = camera.rotate(.init(0, 1, 0))
    let forward = camera.rotate(.init(0, 0, -1))
    // The complete witness segment lies in the five-metre ball.
    // Recompute at each exposure to include new doors and people.
    let objects = e.world.boxes.dropFirst().filter { $0.distance(from: camera.position) <= 5.001 }
    let tile = Reachability.tile(camera.position)
    for x in -1...1 {
      for z in -1...1 {
        let key = tile &+ SIMD2(x, z)
        guard var remaining = buckets.removeValue(forKey: key) else { continue }
        defer { if !remaining.isEmpty { buckets[key] = remaining } }
        for i in remaining.indices.reversed() {
          let delta = remaining[i].centre - camera.position
          let depth = (forward * delta).sum()
          guard abs((right * delta).sum()) * lens.fx < depth * 0.5,
            abs((up * delta).sum()) * lens.fy < depth * 0.5,
            let ray = remaining[i].visible(camera.position, objects)
          else { continue }
          accepted(remaining[i], depth)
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
  }
}
