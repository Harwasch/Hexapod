import DroneKit
import Foundation

typealias Point = SIMD3<Double>
typealias Flat = SIMD2<Double>

extension Point {
  var length: Double { (self * self).sum().squareRoot() }
  var flat: Flat { .init(x, z) }
  var sane: Bool { (self * self).sum() < 1e8 }
  func cross(_ v: Point) -> Point { .init(y * v.z - z * v.y, z * v.x - x * v.z, x * v.y - y * v.x) }
}

extension Pose {
  var sane: Bool { position.sane && abs((rotation * rotation).sum() - 1) < 0.0001 }
  func rotate(_ v: Point) -> Point {
    let r = Point(rotation.x, rotation.y, rotation.z)
    return v + 2 * r.cross(rotation.w * v + r.cross(v))
  }
  var yaw: Double {
    let f = rotate(Point(0, 0, -1))
    return atan2(f.x, -f.z)
  }
}

func wrapped(_ angle: Double) -> Double { atan2(sin(angle), cos(angle)) }

extension ScanSpace {
  func allows(_ p: Flat, margin: Double) -> Bool {
    var inside = false
    guard var a = outline.last else { return false }
    for b in outline {
      let e = b - a
      let v = p - a
      if (a.y > p.y) != (b.y > p.y), v.x < e.x * v.y / e.y { inside.toggle() }
      let n = (e * e).sum()
      let gap = n > 0 ? v - e * min(1, max(0, (e * v).sum() / n)) : v
      if (gap * gap).sum() <= margin * margin { return false }
      a = b
    }
    return inside
  }

  var valid: Bool {
    guard (3...256).contains(outline.count), abs(floor) < 10000, abs(ceiling) < 10000,
      ceiling - floor > 1.5, outline.allSatisfy({ ($0 * $0).sum() < 1e8 })
    else { return false }
    var polygon = outline
    if polygon.first == polygon.last { polygon.removeLast() }
    func side(_ a: Flat, _ b: Flat, _ p: Flat) -> Double {
      (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
    }
    for i in polygon.indices {
      let a = polygon[i]
      let b = polygon[(i + 1) % polygon.count]
      guard a != b else { return false }
      for j in (i + 2)..<max(i + 2, polygon.count) where i != 0 || j != polygon.count - 1 {
        let c = polygon[j]
        let d = polygon[(j + 1) % polygon.count]
        if side(a, b, c) * side(a, b, d) <= 0 && side(c, d, a) * side(c, d, b) <= 0
          && max(a.x, b.x) >= min(c.x, d.x) && max(c.x, d.x) >= min(a.x, b.x)
          && max(a.y, b.y) >= min(c.y, d.y) && max(c.y, d.y) >= min(a.y, b.y)
        {
          return false
        }
      }
    }
    return polygon.count >= 3
  }
}

/// Signed lattice indices. Dominant storage is the sparse cell hash table.
struct Key: Hashable, Sendable, Codable, Comparable {
  static let size = 0.16
  var x, y, z: Int32
  init(_ p: Point) {
    x = Int32(floor(p.x / Self.size))
    y = Int32(floor(p.y / Self.size))
    z = Int32(floor(p.z / Self.size))
  }
  init(_ x: Int32, _ y: Int32, _ z: Int32) {
    self.x = x
    self.y = y
    self.z = z
  }
  var centre: Point { (Point(Double(x), Double(y), Double(z)) + 0.5) * Self.size }
  var column: Key { .init(x, 0, z) }
  static func < (a: Key, b: Key) -> Bool { (a.x, a.y, a.z) < (b.x, b.y, b.z) }
  static func + (a: Key, b: Key) -> Key { .init(a.x + b.x, a.y + b.y, a.z + b.z) }
  static let neighbours = [
    Key(1, 0, 0), Key(-1, 0, 0), Key(0, 1, 0), Key(0, -1, 0), Key(0, 0, 1), Key(0, 0, -1),
  ]
  func hash(into h: inout Hasher) {
    h.combine((Int(x) << 42) ^ (Int(y) << 21) ^ Int(z))
  }
}
