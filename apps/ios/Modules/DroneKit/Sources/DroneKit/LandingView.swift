import Foundation

/// Measured bounds over a complete square in spin coordinates, including the
/// intervening air up to clearThrough. See BENCH.md, CONTRACT. No interpolation.
public struct LandingSurface: Sendable {
  public enum Source: Sendable { case spin, depth(Double) }
  public let source: Source
  public let centre: SIMD3<Double>
  public let halfWidth, error, slope, relief, clearThrough: Double
  public let minimumReturns: Int

  public init(source: Source, centre: SIMD3<Double>, halfWidth: Double, error: Double,
    slope: Double, relief: Double, clearThrough: Double, minimumReturns: Int)
  {
    self.source = source
    self.centre = centre
    self.halfWidth = halfWidth
    self.error = error
    self.slope = slope
    self.relief = relief
    self.clearThrough = clearThrough
    self.minimumReturns = minimumReturns
  }
}

/// One successful comparison. Only the tracker can supply a registered reference
/// from the same measured surface. Never reuse a comparison on a later picture.
public struct LandingView: Sendable {
  public let time: Double
  public let surface: LandingSurface
  let camera: Pose
  let lens: Lens
  let drift: Double

  /// reference is the old ground appearance projected into THIS native luma
  /// grid. A missing, occluded or ambiguous pixel has no reference (nil).
  /// Assumed simulation thresholds only. Exact equality deliberately refuses
  /// even small unresolved changes until a noise model has been measured.
  public init?(surface s: LandingSurface, drift: Double, camera: Pose,
    picture: CameraFrame, reference: [UInt8?])
  {
    let w = picture.width, h = picture.height, lens = picture.lens
    guard (1...8192).contains(w), (1...8192).contains(h),
      picture.luma.count == w * h, reference.count == w * h,
      s.minimumReturns >= 2, (0...0.05).contains(s.error),
      (0...0.14).contains(s.slope), (0...0.10).contains(s.relief),
      s.relief + 2 * s.error <= 0.10, s.clearThrough.isFinite,
      s.halfWidth.isFinite, s.halfWidth > 0, drift.isFinite, drift >= 0,
      camera.rotation.unitRotation, camera.rotation.rotate([0, 0, -1]).y <= -sin(.pi / 4),
      lens.calibrated, lens.fx.isFinite, lens.fx > 0, lens.fy.isFinite, lens.fy > 0
    else { return nil }

    // A rectangular enclosure of the projected prism includes edge pixels
    // under perspective, yaw and height uncertainty. Refuse any clipping.
    let q = camera.rotation
    let inverse = SIMD4(-q.x, -q.y, -q.z, q.w)
    var left = w, right = 0, top = h, bottom = 0
    for x in [-s.halfWidth, s.halfWidth] {
      for z in [-s.halfWidth, s.halfWidth] {
        let bound = s.relief + s.error + drift
        for y in [-bound, bound] {
          let p = inverse.rotate(s.centre + SIMD3(x, y, z) - camera.position)
          guard p.z < 0, p.z.isFinite else { return nil }
          let u = Double(w) * (lens.cx - lens.fx * p.x / p.z)
          let v = Double(h) * (lens.cy + lens.fy * p.y / p.z)
          guard (0..<Double(w)).contains(u), (0..<Double(h)).contains(v) else { return nil }
          left = min(left, Int(u))
          right = max(right, Int(u))
          top = min(top, Int(v))
          bottom = max(bottom, Int(v))
        }
      }
    }
    guard right - left >= 8, bottom - top >= 8 else { return nil }
    for y in top...bottom {
      for x in left...right {
        let i = y * w + x
        let value = picture.luma[i]
        guard reference[i] == value, (24...231).contains(value) else { return nil }
        // Demand local detail throughout. A flat or defocused patch is ambiguous.
        let dx = x == right ? -1 : 1, dy = y == bottom ? -w : w
        guard max(abs(Int(value) - Int(picture.luma[i + dx])),
          abs(Int(value) - Int(picture.luma[i + dy]))) >= 12 else { return nil }
      }
    }
    self.surface = s
    self.drift = drift
    self.time = picture.time
    self.camera = camera
    self.lens = lens
  }

  func covers(_ p: SIMD3<Double>, radius: Double, since launch: Double) -> Bool {
    if case .depth(let stamp) = surface.source {
      guard stamp >= launch, stamp <= time else { return false }
    }
    let d = p - surface.centre
    return max(abs(d.x), abs(d.z)) + radius + drift + surface.error <= surface.halfWidth
      && p.y + radius <= surface.clearThrough && d.y > surface.error + drift + surface.relief
      && d.y <= 100
  }
}
