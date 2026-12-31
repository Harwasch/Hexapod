import DroneKit
import DroneSimulated
import Foundation

/// Independent truth lattice. Cache occupancy at each sample, including
/// half-step tests for the thinner vertical extent. No planner inputs.
struct Reachability {
  let world: SimulatedWorld
  let origin: P
  let nx, ny, nz: Int
  let low: SIMD3<Int>
  let gap: P
  var occupied: [UInt8]
  var local = [SIMD2<Int>: [SimBox]]()

  static func tile(_ p: P) -> SIMD2<Int> {
    SIMD2(Int(floor(p.x / 5)), Int(floor(p.z / 5)))
  }
  func objects(_ p: P) -> [SimBox] { local[Self.tile(p)] ?? [] }

  init(_ world: SimulatedWorld) {
    self.world = world
    let h = SimulatedWorld.profile.halfExtents
    let radius = hypot(h.x, h.z) + 0.08
    gap = P(radius, h.y + 0.08, radius)
    let a = world.space.outline[0]
    let b = world.space.outline[2]
    origin = world.launch.position + P(0, 1.2, 0)
    low = SIMD3<Int>(((P(a.x, world.space.floor, a.y) - origin) / 0.4).rounded(.down))
    let high = SIMD3<Int>(((P(b.x, world.space.ceiling, b.y) - origin) / 0.4).rounded(.up))
    nx = high.x - low.x + 1
    ny = high.y - low.y + 1
    nz = high.z - low.z + 1
    occupied = .init(repeating: 0, count: nx * ny * nz)
    for object in world.boxes.dropFirst() {
      let first = Self.tile(object.low - 5.5)
      let last = Self.tile(object.high + 5.5)
      for x in first.x...last.x {
        for z in first.y...last.y { local[.init(x, z), default: []].append(object) }
      }
    }
    let centre = index(.zero)
    occupied[centre] = 1
    var queue = [centre]
    var head = 0
    let offsets = [1, -1, nx, -nx, nx * ny, -nx * ny]
    while head < queue.count {
      let i = queue[head]
      head += 1
      let from = point(i)
      for step in offsets {
        let j = i + step
        guard occupied.indices.contains(j), occupied[j] == 0 else { continue }
        let p = point(j)
        guard p.x >= a.x + radius, p.z >= a.y + radius, p.x <= b.x - radius, p.z <= b.y - radius,
          p.y > world.groundHeight(x: p.x) + gap.y + radius * abs(world.slope),
          p.y < world.space.ceiling - gap.y
        else {
          occupied[j] = 2
          continue
        }
        let candidates = objects(p)
        guard !candidates.contains(where: { $0.intersects(from: from, to: p, halfExtents: gap) })
        else { continue }
        occupied[j] = 1
        queue.append(j)
      }
    }
  }

  func index(_ k: SIMD3<Int>) -> Int {
    ((k.z - low.z) * ny + k.y - low.y) * nx + k.x - low.x
  }
  func point(_ i: Int) -> P {
    origin + P(Double(i % nx + low.x), Double((i / nx) % ny + low.y), Double(i / (nx * ny) + low.z))
      * 0.4
  }

  func reachable(_ patch: Surface.Patch) -> Bool {
    let normal = patch.normal
    let p = patch.centre
    // Exterior faces have no possible positive-incidence witness.
    let a = world.space.outline[0]
    let b = world.space.outline[2]
    if p.y < world.groundHeight(x: p.x) || (normal.y > 0 && p.y >= world.space.ceiling - gap.y)
      || (normal.y == -1 && p.y <= world.space.floor + gap.y)
      || (normal.x == -1 && p.x <= a.x + gap.x) || (normal.x == 1 && p.x >= b.x - gap.x)
      || (normal.z == -1 && p.z <= a.y + gap.z) || (normal.z == 1 && p.z >= b.y - gap.z)
    {
      return false
    }
    let boxes = objects(patch.centre)
    let q = patch.centre + patch.normal * 0.00001
    if boxes.contains(where: { $0.intersects(from: q, to: q) }) { return false }
    let k = SIMD3<Int>(((patch.centre - origin) / 0.4).rounded(.toNearestOrAwayFromZero))
    var test = patch
    func check(_ i: Int) -> Bool {
      guard occupied[i] == 1, let ray = test.visible(point(i), boxes) else { return false }
      if test.first != nil { return true }
      test.first = ray
      return false
    }
    // Try nearby witnesses first, then exhaust every possible pair with
    // the original first-ray convention within the five-metre radius.
    for z in -2...2 {
      for y in -2...2 {
        for x in -2...2 {
          let j = index(k &+ SIMD3(x, y, z))
          if occupied.indices.contains(j), check(j) { return true }
        }
      }
    }
    for z in max(0, k.z - low.z - 13)...min(nz - 1, k.z - low.z + 13) {
      for y in max(0, k.y - low.y - 13)...min(ny - 1, k.y - low.y + 13) {
        let base = (z * ny + y) * nx
        for x in max(0, k.x - low.x - 13)...min(nx - 1, k.x - low.x + 13) {
          if check(base + x) { return true }
        }
      }
    }
    return false
  }
}
