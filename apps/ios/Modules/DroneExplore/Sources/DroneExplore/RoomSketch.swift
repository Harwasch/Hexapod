import DroneKit
import Foundation

struct RoomPatch {
  let centre, normal: Point
  let area: Double
}

/// Photographic hints only. Keep one local tangent per 32 cm bin. A later
/// observation can replace a hint, but only Survey can change the air map.
struct RoomSketch {
  private var samples = [Key: RoomPatch]()

  mutating func observe(_ d: DepthView) {
    let w = d.width
    let h = d.height
    let lens = d.lens
    guard (3...8192).contains(w), (3...8192).contains(h), d.metres.count == w * h,
      d.camera.sane, lens.calibrated, lens.fx > 0, lens.fy > 0
    else { return }
    func point(_ x: Int, _ y: Int) -> Point? {
      let z = Double(d.metres[y * w + x])
      guard (0.15...12).contains(z) else { return nil }
      let u = ((Double(x) + 0.5) / Double(w) - lens.cx) / lens.fx
      let v = (lens.cy - (Double(y) + 0.5) / Double(h)) / lens.fy
      return d.camera.position + d.camera.rotate(Point(u, v, -1) * z)
    }
    for y in stride(from: 0, to: h - 2, by: 2) {
      for x in stride(from: 0, to: w - 2, by: 2) {
        guard let p = point(x, y), p.sane, let a = point(x + 2, y), let b = point(x, y + 2),
          (a - p).length < 0.35, (b - p).length < 0.35
        else { continue }
        let n = (b - p).cross(a - p)
        guard n.length > 0 else { continue }
        samples[Key(p / 2)] = RoomPatch(centre: p, normal: n / n.length, area: 0.32 * 0.32)
      }
    }
  }

  func patches(in map: Volume) -> [RoomPatch] {
    samples.keys.sorted().compactMap { key in
      guard let patch = samples[key], map.state(Key(patch.centre)) != .free else { return nil }
      return patch
    }
  }
}

extension RoomTour {
  /// A rectangular shell is a prior, including the space behind furniture.
  /// A height limit alone does not put a roof over a parcel.
  func shell() -> [RoomPatch] {
    let size = high - low
    let pitch = wide ? 1.0 : 0.32
    var patches = [RoomPatch]()
    for axis in 0..<3 {
      let u = (axis + 1) % 3
      let v = (axis + 2) % 3
      let m = Int(ceil(size[u] / pitch))
      let n = Int(ceil(size[v] / pitch))
      for sign in [1.0, -1.0] where roof || (axis == 1 && sign > 0) {
        var normal = Point.zero
        normal[axis] = sign
        var p = low
        if sign < 0 { p[axis] = high[axis] }
        for i in 0..<m {
          p[u] = low[u] + (Double(i) + 0.5) * size[u] / Double(m)
          for j in 0..<n {
            p[v] = low[v] + (Double(j) + 0.5) * size[v] / Double(n)
            patches.append(
              RoomPatch(centre: p, normal: normal, area: size[u] * size[v] / Double(m * n)))
          }
        }
      }
    }
    return patches
  }

  func interior(_ sketch: RoomSketch, map: Volume) -> [RoomPatch] {
    sketch.patches(in: map).filter { patch in
      let p = patch.centre
      return (p - low).min() > 0.12 && (high - p).min() > 0.12
    }
  }

  func plan(
    _ sketch: RoomSketch, map: Volume, detailAfter: [RoomView]? = nil, coveredBy: [RoomView] = [],
    surfaceDetail: Bool = false, surfaceOnly: Bool = false,
    excluding: Set<RoomAttempt> = [], station: (Point) -> Bool = { _ in true }
  ) -> RoomRoute? {
    let furniture = interior(sketch, map: map)
    let occupied = Set(furniture.map { Key($0.centre / 2) })
    let closed = Set(occupied.flatMap { k in [k] + Key.neighbours.map { k + $0 } })
    func clear(_ a: Point, _ b: Point) -> Bool {
      let steps = max(1, Int(ceil((b - a).length / Key.size)))
      for i in 0...steps {
        let p = a + (b - a) * (Double(i) / Double(steps))
        if closed.contains(Key(p / 2)) || map.state(Key(p)) == .solid { return false }
      }
      return true
    }
    return solve(
      shell() + furniture, detailAfter: detailAfter, coveredBy: coveredBy,
      surfaceDetail: surfaceDetail, surfaceOnly: surfaceOnly, excluding: excluding,
      station: station, clear: clear
    ) { patch, camera in
      let d = camera - patch.centre
      let steps = Int(ceil(d.length / Key.size))
      for i in 3..<max(3, steps) {
        if occupied.contains(Key((patch.centre + d * (Double(i) / Double(steps))) / 2)) {
          return false
        }
      }
      return true
    }
  }
}
