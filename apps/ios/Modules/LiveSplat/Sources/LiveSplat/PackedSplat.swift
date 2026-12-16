import Foundation

/// Same scalar layout on disk and in Metal. Keep XYZ exact for depth ties,
/// picking and finite cuts. Factor A Aᵀ as L Lᵀ so rounding cannot make
/// a thin ellipse indefinite. A shared exponent also covers tiny splats.
struct PackedSplat: Sendable {
  let x, y, z: Float
  let rgba: UInt32
  let xx, yx, yy, zx, zy, zz: Float16
  let scale: Float

  var position: SIMD3<Float> { SIMD3(x, y, z) }
  var color: SIMD4<Float> {
    SIMD4(Float(rgba & 255), Float((rgba >> 8) & 255),
      Float((rgba >> 16) & 255), Float(rgba >> 24)) / 255
  }

  func row(_ i: Int) -> SIMD3<Float> {
    switch i {
    case 0: return SIMD3(Float(xx), 0, 0) * scale
    case 1: return SIMD3(Float(yx), Float(yy), 0) * scale
    default: return SIMD3(Float(zx), Float(zy), Float(zz)) * scale
    }
  }

  init(_ g: SavedGaussian) throws {
    let p = g.position
    x = p.x
    y = p.y
    z = p.z
    guard x.isFinite, y.isFinite, z.isFinite else { throw LiveSplatError.invalidGaussian }
    let c = SIMD4<UInt32>((g.color * 255).rounded(.toNearestOrEven))
    rgba = c.x | c.y << 8 | c.z << 16 | c.w << 24

    // Right Givens rotations zero the upper triangle, even for rank-deficient A.
    var a = SIMD3<Double>(g.axisX.xyz3)
    var b = SIMD3<Double>(g.axisY.xyz3)
    var d = SIMD3<Double>(g.axisZ.xyz3)
    func rotate(_ u: inout SIMD3<Double>, _ v: inout SIMD3<Double>, _ i: Int) {
      if v[i] == 0 { return }
      let norm = sqrt(u[i] * u[i] + v[i] * v[i])
      let cosine = u[i] / norm, sine = v[i] / norm
      let first = u * cosine + v * sine
      v = v * cosine - u * sine
      u = first
    }
    rotate(&a, &b, 0)
    rotate(&a, &d, 0)
    rotate(&b, &d, 1)
    let magnitude = max(abs(a.x), abs(a.y), abs(a.z), abs(b.y), abs(b.z), abs(d.z))
    scale = max(Float.leastNormalMagnitude, Float(magnitude))
    guard scale.isFinite, (a.x+a.y+a.z+b.y+b.z+d.z).isFinite else {
      throw LiveSplatError.invalidGaussian
    }
    let inverse = 1 / Double(scale)
    xx = Float16(a.x * inverse)
    yx = Float16(a.y * inverse)
    yy = Float16(b.y * inverse)
    zx = Float16(a.z * inverse)
    zy = Float16(b.z * inverse)
    zz = Float16(d.z * inverse)
  }
}
