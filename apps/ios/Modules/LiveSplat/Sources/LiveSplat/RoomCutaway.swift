import Foundation

func meshCross(_ a: SIMD3<Float>, _ b: SIMD3<Float>) -> SIMD3<Float> {
  SIMD3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x)
}

/// Four float4s shared with Metal. The slab has finite extent along both
/// tangents, so a wall doesn't erase an entire slice of the property.
public struct RoomSlab: Sendable {
  let plane, u, v, centre: SIMD4<Float>
  var kind: UInt8 { UInt8(centre.w) }
  public func faces(_ eye: SIMD3<Float>) -> Bool {
    meshDot(plane.xyz3, eye - centre.xyz3) > 0
  }
  public func contains(_ point: SIMD3<Float>) -> Bool {
    let d = point - centre.xyz3
    return abs(meshDot(d, plane.xyz3)) <= plane.w && abs(meshDot(d, u.xyz3)) <= u.w
      && abs(meshDot(d, v.xyz3)) <= v.w
  }
}

extension SIMD4 where Scalar == Float {
  var xyz3: SIMD3<Float> { SIMD3(x, y, z) }
}

public struct RoomCutaway: Sendable {
  public let slabs: [RoomSlab]
  public func active(eye: SIMD3<Float>, enabled: Bool) -> [RoomSlab] {
    enabled ? Array(slabs.lazy.filter { $0.faces(eye) }.prefix(16)) : []
  }
  private struct Group {
    let normal, origin, u, v: SIMD3<Float>
    let kind: UInt8
    var low = SIMD2<Float>(repeating: .infinity)
    var high = SIMD2<Float>(repeating: -.infinity)
    var area: Float = 0
    mutating func include(_ p: SIMD3<Float>) {
      let q = SIMD2(meshDot(p - origin, u), meshDot(p - origin, v))
      low = SIMD2(min(low.x, q.x), min(low.y, q.y))
      high = SIMD2(max(high.x, q.x), max(high.y, q.y))
    }
    var slab: RoomSlab {
      let mid = (low + high) / 2
      let extent = (high - low) / 2 + 0.05
      return RoomSlab(
        plane: SIMD4(normal, 0.12), u: SIMD4(u, extent.x),
        v: SIMD4(v, extent.y), centre: SIMD4(origin + u * mid.x + v * mid.y, Float(kind)))
    }
  }

  public init(mesh: ScanMesh) {
    var groups: [Group] = []
    let up = SIMD3<Float>(0, 1, 0)
    // The camera session can begin outside the scanned room. Prefer the
    // area-weighted floor centre to orient walls regardless of face winding.
    var inside = SIMD3<Float>.zero
    var floorWeight: Float = 0
    for face in mesh.faces where face.classification == 2 {
      let a = mesh.vertices[Int(face.indices.x)]
      let b = mesh.vertices[Int(face.indices.y)]
      let c = mesh.vertices[Int(face.indices.z)]
      let weight = abs(meshCross(b - a, c - a).y)
      inside += ((a + b + c) / 3) * weight
      floorWeight += weight
    }
    if floorWeight > 0 { inside /= floorWeight }
    for face in mesh.faces where face.classification == 1 || face.classification == 3 {
      let a = mesh.vertices[Int(face.indices.x)]
      let b = mesh.vertices[Int(face.indices.y)]
      let c = mesh.vertices[Int(face.indices.z)]
      let cross = meshCross(b - a, c - a)
      let area = sqrt(meshDot(cross, cross)) * 0.5
      guard area > 0 else { continue }
      let centre = (a + b + c) / 3
      var n = cross / (2 * area)
      if face.classification == 3 {
        guard abs(n.y) > 0.85 else { continue }
        n = up
      } else {
        guard abs(n.y) < 0.25 else { continue }
        n.y = 0
        n /= sqrt(meshDot(n, n))
        if meshDot(n, centre - inside) < 0 { n = -n }
      }
      let index =
        groups.firstIndex {
          $0.kind == face.classification && meshDot($0.normal, n) > 0.98
            && abs(meshDot($0.normal, centre - $0.origin)) < 0.08
        } ?? groups.count
      if index == groups.count {
        guard groups.count < 128 else { continue }
        let u = face.classification == 3 ? SIMD3<Float>(1, 0, 0) : meshCross(up, n)
        groups.append(
          Group(
            normal: n, origin: centre, u: u, v: meshCross(n, u),
            kind: face.classification))
      }
      groups[index].include(a)
      groups[index].include(b)
      groups[index].include(c)
      groups[index].area += area
    }
    slabs = groups.sorted { $0.area > $1.area }.map(\.slab)
  }
}

extension ScanMesh {
  /// Pick the closest visible triangle, respecting the same cuts as the shader.
  public func hit(eye: SIMD3<Float>, ray: SIMD3<Float>, cuts: [RoomSlab]) -> SIMD3<Float>? {
    var nearest = Float.infinity
    for face in faces {
      let a = vertices[Int(face.indices.x)]
      let e = vertices[Int(face.indices.y)] - a
      let f = vertices[Int(face.indices.z)] - a
      let h = meshCross(ray, f)
      let det = meshDot(e, h)
      guard det != 0 else { continue }
      let s = eye - a
      let u = meshDot(s, h) / det
      guard u >= 0, u <= 1 else { continue }
      let q = meshCross(s, e)
      let v = meshDot(ray, q) / det
      guard v >= 0, u + v <= 1 else { continue }
      let t = meshDot(f, q) / det
      guard t > 0, t < nearest else { continue }
      let p = eye + ray * t
      if !cuts.contains(where: { $0.kind == face.classification && $0.contains(p) }) { nearest = t }
    }
    return nearest.isFinite ? eye + ray * nearest : nil
  }
}

extension SplatOrbit {
  public mutating func pan(x: Float, y: Float, viewportHeight: Float, focal: Float) {
    guard viewportHeight > 0 else { return }
    let p = pose
    let right = SIMD3(p[0], p[4], p[8])
    let up = SIMD3(p[1], p[5], p[9])
    center += (up * y - right * x) * (2 * distance / (viewportHeight * focal))
  }
}
