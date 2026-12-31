import DroneKit
import Foundation

extension Mission {
  /// Select the search pattern by the extent of the requested scan. A
  /// close-detail order for a large site also gets an overview first.
  var usesStrips: Bool {
    scan.contains { area in
      let xs = area.outline.map(\.x)
      let zs = area.outline.map(\.y)
      return max(xs.max()! - xs.min()!, zs.max()! - zs.min()!) > 20
    }
  }
}

/// One-metre plan samples are hints for view selection, never flight evidence.
/// The benchmark independently scores occlusion and surface normals.
struct Detail: Codable, Sendable {
  typealias Index = SIMD2<Int>
  var overview = [Index: Sight]()
  var close = [Index: Sight]()
  var valid: Bool {
    [overview, close].allSatisfy { table in
      table.count <= 200_000
        && table.allSatisfy { k, s in
          k.min() >= -10000 && k.max() <= 10000 && abs(s.direction.length - 1) < 1e-5
        }
    }
  }

  static func index(_ p: Flat) -> Index { Index(Int(floor(p.x)), Int(floor(p.y))) }

  mutating func observe(_ view: DepthView, map: Volume) {
    let dx = view.camera.rotate(Point(1, 0, 0))
    let dy = view.camera.rotate(Point(0, -1, 0))
    let axis = view.camera.rotate(Point(0, 0, -1))
    let lens = view.lens
    let f = 3840 * lens.fx
    let stride = max(1, view.width / 32)
    for y in Swift.stride(from: 0, to: view.height, by: stride) {
      let v = ((Double(y) + 0.5) / Double(view.height) - lens.cy) / lens.fy
      let row = axis + dy * v
      for x in Swift.stride(from: 0, to: view.width, by: stride) {
        let z = Double(view.metres[y * view.width + x])
        guard z > 0, z <= 100 else { continue }
        let u = ((Double(x) + 0.5) / Double(view.width) - lens.cx) / lens.fx
        let ray = (row + dx * u) * z
        guard ray.y < -0.1 else { continue }
        let gsd = (ray * ray).sum() / (-ray.y * f)
        let hit = view.camera.position + ray
        guard gsd <= 0.01, hit.sane, map.scans(hit) else { continue }
        let key = Self.index(hit.flat)
        let unit = ray / ray.length
        overview[key, default: Sight(direction: unit)].see(unit)
        if gsd <= 0.0025 { close[key, default: Sight(direction: unit)].see(unit) }
      }
    }
  }
}

struct Strip: Sendable {
  let start, end: Flat
  let width: Double
  let near: Bool
  let area: Int

  /// Rate both possible approaches. Use coarse cross-sections of the
  /// projected swath and discount observations still needing parallax.
  func value(from p: Point, observed: Detail, speed: Double) -> (score: Double, waypoints: [Flat]) {
    let delta = end - start
    let length = (delta * delta).sum().squareRoot()
    guard length > 0 else { return (0, []) }
    let cross = Flat(-delta.y, delta.x) * (width / length)
    let count = max(1, min(128, Int(ceil(length / 2))))
    var missing = 0.0
    for i in 0..<count {
      let centre = start + delta * ((Double(i) + 0.5) / Double(count))
      for shift in [-0.38, 0, 0.38] {
        let index = Detail.index(centre + cross * shift)
        let sight = near ? observed.close[index] : observed.overview[index]
        if sight?.covered != true { missing += sight == nil ? 1 : 0.65 }
      }
    }
    func distance(_ q: Flat) -> Double {
      let d = q - p.flat
      return (d * d).sum().squareRoot()
    }
    let a = distance(start)
    let b = distance(end)
    let seconds = 4 + (length + min(a, b)) / speed
    return (
      length * width * missing / (3 * Double(count) * seconds),
      a <= b ? [start, end] : [end, start]
    )
  }
}

extension Detail {
  /// ScanProgress refers to the surface discovered so far. Recheck
  /// membership after a guide edit. The independent benchmark keeps
  /// unseen land in its denominator throughout.
  func coverage(in mission: Mission) -> Double {
    var seen = 0
    var total = 0
    for (index, sight) in overview {
      let x = Double(index.x) + 0.5
      let z = Double(index.y) + 0.5
      guard
        mission.scan.contains(where: { area in
          let height = ((area.floor ?? 0) + (area.ceiling ?? 0)) / 2
          return area.includes(Point(x, height, z))
        })
      else { continue }
      total += 1
      let observation = mission.detail == .overview ? sight : close[index]
      if observation?.covered == true { seen += 1 }
    }
    return Double(seen) / Double(max(1, total))
  }
}
