import Foundation

extension LandingView {
  /// Simulation only. DroneTrack has independently registered the whole
  /// prism, vetoed ambiguous alignment and checked local residuals. Repeat
  /// coverage, exposure and residual checks at the module boundary. The
  /// original exact initializer remains available to historical callers.
  @_spi(RegisteredGround)
  public init?(registered s: LandingSurface, drift: Double, camera: Pose,
    picture: CameraFrame, reference: [UInt8?])
  {
    let w = picture.width, h = picture.height, k = picture.lens
    let q = camera.rotation
    guard (32...4096).contains(w), (32...4096).contains(h),
      picture.luma.count == w * h, reference.count == w * h,
      picture.time.isFinite, picture.time >= 0, s.minimumReturns >= 2,
      (0...0.05).contains(s.error), (0...0.14).contains(s.slope),
      (0...0.10).contains(s.relief), s.relief + 2 * s.error <= 0.10,
      s.clearThrough.isFinite, (0.05...1).contains(s.halfWidth),
      (0...0.12).contains(drift), q.unitRotation, q.rotate([0, 0, -1]).y < -0.70,
      k.calibrated, (0.1...8).contains(k.fx), (0.1...8).contains(k.fy),
      (0...1).contains(k.cx), (0...1).contains(k.cy)
    else { return nil }
    let inverse = SIMD4(-q.x, -q.y, -q.z, q.w)
    var l = w, r = 0, t = h, b = 0
    let extent = s.relief + s.error + drift
    for x in [-s.halfWidth, s.halfWidth] {
      for z in [-s.halfWidth, s.halfWidth] {
        for y in [-extent, extent] {
          let p = inverse.rotate(s.centre + SIMD3(x, y, z) - camera.position)
          guard p.z < -0.1, p.z.isFinite else { return nil }
          let u = Double(w) * (k.cx - k.fx * p.x / p.z)
          let v = Double(h) * (k.cy + k.fy * p.y / p.z)
          guard (0..<Double(w)).contains(u), (0..<Double(h)).contains(v) else { return nil }
          l = min(l, Int(u))
          r = max(r, Int(u))
          t = min(t, Int(v))
          b = max(b, Int(v))
        }
      }
    }
    guard r - l >= 31, b - t >= 31 else { return nil }
    let near = camera.position.y - s.centre.y + extent <= 1.5
      && min(k.fx * Double(w), k.fy * Double(h)) >= 240
    var sum = 0
    for y in t...b {
      for x in l...r {
        let i = y * w + x, value = picture.luma[i]
        guard let old = reference[i], (24...231).contains(value), (24...231).contains(old)
        else { return nil }
        let delta = Int(value) - Int(old)
        guard abs(delta) <= (near ? 44 : 36) else { return nil }
        sum += delta * delta
      }
    }
    guard sum <= 64 * (r - l + 1) * (b - t + 1) else { return nil }
    for row in stride(from: t, through: b, by: 10) {
      for col in stride(from: l, through: r, by: 10) {
        let first = min(row, b - 9) * w + min(col, r - 9)
        var low = 255, high = 0, block = 0
        for j in 0..<10 {
          for i in 0..<10 {
            let p = first + j * w + i
            guard let old = reference[p] else { return nil }
            let value = Int(picture.luma[p])
            low = min(low, value)
            high = max(high, value)
            let e = value - Int(old)
            block += e * e
          }
        }
        guard block <= 14400 else { return nil }
        if high - low < 12 {
          guard picture.rgb?.count == w * h * 3, block <= 8100 else { return nil }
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
