import Foundation

/// The motion blur the next frame will carry, predicted from consecutive ARKit poses.
///
/// During a shutter of `t` seconds, a camera turning at `ω` rad/s and moving at `v` m/s smears
/// a point at depth `d` across about
///
///     blur_px ≈ t · fx · (ω + v / d)
///
/// pixels (small angles; `fx` in recorded-image pixels; `v` taken whole, not only its part
/// across the view, so the estimate errs high). Holding one pixel at the capped 1/250 s shutter:
///
/// - 3840x2160 (fx ≈ 2830 px): ω ≤ 1 / (2830 · 0.004) = 0.088 rad/s, about 5°/s, or 0.13 m/s
///   sideways at 1.5 m;
/// - 1920x1440 (fx ≈ 1414 px): about 10°/s, or 0.27 m/s at 1.5 m.
///
/// So "steady" below one pixel, "slow down" to three, and "too fast" above; a 3 px smear at 4K
/// is still under 1.5 px once training downsamples to 1440p.
public struct MotionBlurMeter: Sendable {
  public enum Level: Equatable, Sendable { case steady, slowDown, tooFast }

  public static let steadyPixels = 1.0
  public static let tooFastPixels = 3.0
  /// When ARKit gives no exposure (simulator, older OS), assume the cap the app sets.
  public static let nominalShutterS = 1.0 / 250
  /// When the depth map has no confident centre sample.
  public static let nominalDepthM = 1.5
  /// Exponential smoothing time constant: about four frames at 15 fps, so a single jerk
  /// shows and a steady sweep does not flicker.
  public var smoothingS = 0.25

  private var previous: (time: Double, rotation: [Double], centre: [Double])?
  public private(set) var blurPixels = 0.0
  public private(set) var angularOK = false

  public init() {}

  public var level: Level {
    blurPixels < Self.steadyPixels
      ? .steady : blurPixels < Self.tooFastPixels ? .slowDown : .tooFast
  }

  /// `transform` is camera-to-world, row-major 4x4 (as CaptureFrame stores it).
  @discardableResult
  public mutating func update(
    time: Double, transform: [Double], focalPx: Double, shutterS: Double?, depthM: Double?
  ) -> Level {
    angularOK = false
    guard transform.count == 16, transform.allSatisfy(\.isFinite), focalPx > 0, time.isFinite
    else { return level }
    let rotation = [0, 1, 2, 4, 5, 6, 8, 9, 10].map { transform[$0] }
    let centre = [transform[3], transform[7], transform[11]]
    defer { previous = (time, rotation, centre) }
    guard let previous, time > previous.time else { return level }
    let dt = time - previous.time
    // ||R - Rprev||²_F = 8 sin²(angle / 2). Subtract before squaring so identical
    // Float poses give zero even when the ARKit columns are slightly short of unit length.
    let chordSquared = zip(previous.rotation, rotation).reduce(0.0) { sum, pair in
      let delta = pair.1 - pair.0
      return sum + delta * delta
    }
    let omega = 2 * asin(min(1, sqrt(chordSquared / 8))) / dt
    let speed =
      sqrt(zip(previous.centre, centre).reduce(0) { $0 + ($1.1 - $1.0) * ($1.1 - $1.0) }) / dt
    let shutter = shutterS.flatMap { $0 > 0 && $0.isFinite ? $0 : nil } ?? Self.nominalShutterS
    let depth = depthM.flatMap { $0 > 0.1 && $0.isFinite ? $0 : nil } ?? Self.nominalDepthM
    angularOK = shutter * focalPx * omega < Self.steadyPixels
    let instant = shutter * focalPx * (omega + speed / depth)
    let alpha = 1 - exp(-dt / max(smoothingS, 1e-3))
    blurPixels += alpha * (instant - blurPixels)
    return level
  }
}

/// What to do with the camera's exposure once it has metered the scene.
///
/// Auto-exposure lets the shutter run long indoors (1/30-1/60 s), which smears every frame
/// of a handheld sweep, and lets brightness and colour drift frame to frame, which the
/// splat then learns as view-dependent colour. But a short shutter is paid for in ISO, and
/// the splat learns sensor noise just as readily as blur. So after about a second of
/// metering the app holds the same exposure (shutter x ISO) with the shortest shutter, no
/// shorter than `minimumShutterS`, using `noiseCeilingISO` for splats and the format's
/// maximum ISO for Model. A metered shutter already at or under 1/250 s is
/// simply locked. Only when the sensor's own ISO range cannot make up the difference do the
/// frames come out darker, by `shortfallEV`.
public struct ExposurePlan: Equatable, Sendable {
  /// Below this the blur gained is under a pixel even at 4K for a slow sweep (CaptureMotion).
  public static let minimumShutterS = 1.0 / 250
  /// Above this phone-sensor noise is visible in a splat; a starting point to tune on device.
  public static let noiseCeilingISO = 1600.0
  public static let meteringS = 1.0

  public var mode: String
  public var durationS: Double
  public var iso: Double
  public var shortfallEV: Double

  public static func plan(
    meteredDurationS: Double, meteredISO: Double,
    minDurationS: Double, maxDurationS: Double, minISO: Double, maxISO: Double, model: Bool = false
  ) -> ExposurePlan {
    let floor = min(max(Self.minimumShutterS, minDurationS), maxDurationS)
    guard meteredDurationS > floor else {
      return ExposurePlan(
        mode: "locked", durationS: meteredDurationS, iso: meteredISO, shortfallEV: 0)
    }
    let exposure = meteredDurationS * meteredISO
    let ceiling = model ? maxISO : max(min(Self.noiseCeilingISO, maxISO), meteredISO)
    let shutter = min(max(floor, exposure / ceiling), meteredDurationS)
    guard shutter < meteredDurationS else {
      return ExposurePlan(
        mode: "locked", durationS: meteredDurationS, iso: meteredISO, shortfallEV: 0)
    }
    let wanted = exposure / shutter
    let iso = min(max(wanted, minISO), maxISO)
    return ExposurePlan(
      mode: "custom", durationS: shutter, iso: iso, shortfallEV: max(0, log2(wanted / iso)))
  }
}

/// Whether ARKit's 4K format can be trusted on this device, from the session's first frames.
///
/// ARKit often delivers scene depth only after tracking has initialized, so a frame without
/// depth proves nothing: only frames that carry depth count. A depth map whose aspect differs
/// from the image's covers another field of view, which normalized intrinsics would map onto
/// the wrong pixels; that is measured evidence, and it rejects 4K on this device for good
/// (`persist`). No depth at all within `noDepthBudgetS` rejects 4K for this session only.
public struct FourKProbe: Sendable {
  public enum Verdict: Equatable, Sendable {
    case pending, accepted
    case rejected(reason: String, persist: Bool)
  }

  public static let depthFramesNeeded = 10
  public static let noDepthBudgetS = 3.0
  /// Relative aspect difference tolerated between depth and image.
  public static let aspectTolerance = 0.02

  private var started: Double?
  private var withDepth = 0
  public private(set) var verdict = Verdict.pending

  public init() {}

  @discardableResult
  public mutating func observe(
    time: Double, imageWidth: Int, imageHeight: Int, depthWidth: Int?, depthHeight: Int?
  ) -> Verdict {
    guard verdict == .pending, imageWidth > 0, imageHeight > 0 else { return verdict }
    let start = started ?? time
    started = start
    guard let depthWidth, let depthHeight, depthWidth > 0, depthHeight > 0 else {
      if time - start >= Self.noDepthBudgetS {
        verdict = .rejected(reason: "noDepth", persist: false)
      }
      return verdict
    }
    let image = Double(imageWidth) / Double(imageHeight)
    let depth = Double(depthWidth) / Double(depthHeight)
    if abs(depth / image - 1) >= Self.aspectTolerance {
      verdict = .rejected(reason: "depthAspect", persist: true)
    } else {
      withDepth += 1
      if withDepth >= Self.depthFramesNeeded { verdict = .accepted }
    }
    return verdict
  }
}
