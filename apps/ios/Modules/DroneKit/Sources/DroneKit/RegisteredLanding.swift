import Foundation

/// Native pixel spans of the projected support prism. Intersect every
/// segment between two vertices with each closed pixel row. This includes
/// every edge of the convex hull, even at oblique pitch and nonzero yaw.
@_spi(RegisteredGround)
public struct LandingRaster {
  public let edges: [Int32]
  public let left, right, top, bottom: Int

  public init?(surface s: LandingSurface, drift: Double, aligned: Pose, picture: CameraFrame) {
    let w = picture.width, h = picture.height, k = picture.lens
    let q = aligned.rotation
    guard (32...4096).contains(w), (32...4096).contains(h),
      picture.luma.count == w * h, picture.time.isFinite, picture.time >= 0,
      s.minimumReturns >= 2, (0...0.05).contains(s.error), (0...0.14).contains(s.slope),
      (0...0.10).contains(s.relief), s.relief + 2 * s.error <= 0.10,
      s.clearThrough.isFinite, (0.05...1).contains(s.halfWidth),
      (0...0.12).contains(drift), q.unitRotation, q.rotate([0, 0, -1]).y < -0.70,
      k.calibrated, (0.1...8).contains(k.fx), (0.1...8).contains(k.fy),
      (0...1).contains(k.cx), (0...1).contains(k.cy)
    else { return nil }
    let inverse = SIMD4(-q.x, -q.y, -q.z, q.w)
    let extent = s.relief + s.error + drift
    var points: [SIMD2<Double>] = []
    for x in [-s.halfWidth, s.halfWidth] {
      for z in [-s.halfWidth, s.halfWidth] {
        for y in [-extent, extent] {
          let p = inverse.rotate(s.centre + SIMD3(x, y, z) - aligned.position)
          guard p.z < -0.1, p.z.isFinite else { return nil }
          let u = Double(w) * (k.cx - k.fx * p.x / p.z)
          let v = Double(h) * (k.cy + k.fy * p.y / p.z)
          guard u > 1.5, u < Double(w) - 1.5, v > 1.5, v < Double(h) - 1.5 else { return nil }
          points.append([u, v])
        }
      }
    }
    var spans = [Int32](repeating: -1, count: 2 * h)
    points.sort { $0.y < $1.y }
    let t = Int(points[0].y), b = Int(points[7].y)
    var l = w, r = 0
    for y in t...b {
      var low = Double(w), high = 0.0
      for i in 0..<7 {
        let a = points[i]
        if a.y > Double(y + 1) { break }
        for j in (i + 1)..<8 {
          let z = points[j]
          if z.y < Double(y) { continue }
          let slope = (z.x - a.x) / max(1e-12, z.y - a.y)
          let start = a.y >= Double(y) ? a.x : a.x + slope * (Double(y) - a.y)
          let end = z.y <= Double(y + 1) ? z.x : z.x + slope * (Double(y + 1) - z.y)
          low = min(low, start, end)
          high = max(high, start, end)
        }
      }
      guard low <= high else { return nil }
      spans[2 * y] = Int32(low)
      spans[2 * y + 1] = Int32(high)
      l = min(l, Int(low))
      r = max(r, Int(high))
    }
    guard r - l >= 31, b - t >= 31 else { return nil }
    (left, right, top, bottom, edges) = (l, r, t, b, spans)
  }
}

extension LandingView {
  /// Simulation only. Preserve the locked exposure pose for the guard.
  /// The independently fitted pose is used only for image correspondence.
  @_spi(RegisteredGround)
  public init?(registered s: LandingSurface, drift: Double, camera: Pose,
    aligned: Pose, picture: CameraFrame, reference: [UInt8?])
  {
    let w = picture.width, h = picture.height, k = picture.lens
    guard reference.count == picture.luma.count, camera.rotation.unitRotation,
      let region = LandingRaster(surface: s, drift: drift, aligned: aligned, picture: picture)
    else { return nil }
    let near = aligned.position.y - s.centre.y + s.relief + s.error + drift <= 1.5
      && min(k.fx * Double(w), k.fy * Double(h)) >= 240
    var sum = 0, count = 0
    for y in region.top...region.bottom {
      let lo = Int(region.edges[2 * y]), hi = Int(region.edges[2 * y + 1])
      for x in lo...hi {
        let i = y * w + x, value = picture.luma[i]
        guard let old = reference[i], (24...231).contains(value), (24...231).contains(old)
        else { return nil }
        let delta = Int(value) - Int(old)
        guard abs(delta) <= (near ? 44 : 36) else { return nil }
        sum += delta * delta
        count += 1
      }
    }
    guard count >= 1024, sum <= 64 * count else { return nil }
    // Repeat the local RMS check for every fully or partly covered block.
    for row in stride(from: region.top, through: region.bottom, by: 10) {
      for col in stride(from: region.left, through: region.right, by: 10) {
        let first = min(row, region.bottom - 9), x = min(col, region.right - 9)
        var low = 255, high = 0, block = 0, n = 0
        for y in first..<(first + 10) {
          let a = max(x, Int(region.edges[2 * y]))
          let b = min(x + 9, Int(region.edges[2 * y + 1]))
          if a > b { continue }
          for u in a...b {
            let p = y * w + u
            guard let old = reference[p] else { return nil }
            let value = Int(picture.luma[p])
            low = min(low, value)
            high = max(high, value)
            let e = value - Int(old)
            block += e * e
            n += 1
          }
        }
        guard block <= 144 * n else { return nil }
        if n >= 50 && high - low < 12 {
          guard picture.rgb?.count == w * h * 3, block <= 81 * n else { return nil }
        }
      }
    }
    self.surface = s
    self.drift = drift
    self.time = picture.time
    self.camera = camera
    self.lens = k
  }
}
