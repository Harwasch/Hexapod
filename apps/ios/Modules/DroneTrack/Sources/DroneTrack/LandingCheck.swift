import DroneKit
import Foundation

/// One per spin frame and sortie. Only spin and a registered vertical climb
/// may supply a baseline. Never learn during approach, hover or descent.
public struct LandingCheck: Sendable {
  private let spin: [SpinScan.Keyframe]
  private let home: SIMD3<Double>
  private var climb: SpinScan.Keyframe?

  public init(scan: SpinScan) {
    home = scan.launch.position
    spin = scan.keyframes.filter { $0.depth.camera.isDownward }
  }

  public mutating func learn(_ frame: CameraFrame, depth: DepthView, pose: PoseEstimate,
    telemetry: Telemetry, since start: Double)
  {
    guard telemetry.flight == .takingOff, (0...4).contains(frame.time - start),
      abs(frame.time - telemetry.receivedAt) <= 0.15, pose.time == frame.time,
      pose.preciseCameraLock(), let p = pose.body?.position,
      hypot(p.x - home.x, p.z - home.z) + pose.positionBound(age: 0) <= 0.15,
      depth.time == frame.time, depth.camera == pose.camera, depth.camera.isDownward,
      let bound = depth.positionBound, bound >= pose.positionBound(age: 0), bound <= 0.05,
      (0...0.05).contains(depth.relativeError), frame.lens.calibrated, depth.lens.calibrated
    else { return }
    climb = .init(picture: frame, depth: depth)
  }

  /// A positive shaft query proves empty air. It supplies no texture and
  /// cannot replace the independent historic ranges or the live exposure.
  public func view(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    telemetry: Telemetry, profile: DroneProfile, map: any FreeSpace, since start: Double)
    -> LandingView?
  {
    let age = now - min(pose.time, telemetry.receivedAt)
    guard profile.simulated, frame.lens == profile.lens, pose.time == frame.time,
      frame.time >= start, (0...0.15).contains(age), pose.preciseCameraLock(age: age),
      let p = pose.body?.position, let camera = pose.camera, camera.isDownward,
      let pitch = telemetry.gimbalPitch, abs(pitch - profile.gimbalRange.lowerBound) < 0.025,
      let brake = profile.fullStick?.braking
    else { return nil }
    let r = (profile.halfExtents * profile.halfExtents).sum().squareRoot() + 0.08
      + pose.sweepBound(age: age, speed: 0, braking: brake, wind: profile.wind)
    guard (0.05...0.9).contains(r) else { return nil }
    let width = r + 0.10
    guard case .clear(let y, let seen) = map.landingShaft(at: p, halfExtents: .init(repeating: width)),
      seen >= start, seen <= frame.time, y.isFinite else { return nil }
    let centre = SIMD3(p.x, y, p.z)
    let references = climb.map { [$0] } ?? spin
    guard let key = references.min(by: {
      abs($0.depth.camera.position.y - p.y) < abs($1.depth.camera.position.y - p.y)
    }), let drift = key.depth.positionBound,
      let surface = Self.measure(key.depth, centre: centre, width: width, top: p.y + width,
        source: climb == nil ? .spin : .depth(key.depth.time))
    else { return nil }
    return Self.compare(frame, pose: pose, now: now, reference: key, surface: surface, drift: drift)
  }

  public static func compare(_ frame: CameraFrame, pose: PoseEstimate, now: Double,
    reference: SpinScan.Keyframe, surface: LandingSurface, drift: Double) -> LandingView?
  {
    guard let camera = pose.camera, let p = pose.body?.position,
      surface.centre.x == p.x, surface.centre.z == p.z,
      let bound = reference.depth.positionBound, drift >= bound,
      pose.positionBound(age: now - pose.time) + drift <= 0.12,
      case .unchanged(let pixels) = GroundAppearance.compare(frame, pose: pose, now: now,
        reference: reference, floorY: surface.centre.y, radius: surface.halfWidth)
    else { return nil }
    return LandingView(surface: surface, drift: drift, camera: camera, picture: frame, reference: pixels)
  }

  /// Direct support in every cell, including both edges. Never average
  /// the registration bound down with the number of rays.
  static func measure(_ d: DepthView, centre: SIMD3<Double>, width: Double, top: Double,
    source: LandingSurface.Source) -> LandingSurface?
  {
    guard let bound = d.positionBound, (0...0.05).contains(bound),
      d.camera.isDownward, d.lens.calibrated, (0...0.1).contains(d.relativeError),
      d.lens.checked(d.width, d.height, count: d.metres.count) != nil,
      (0.05...1).contains(width), top.isFinite else { return nil }
    let n = Int(ceil(2 * width / 0.08))
    let step = 2 * width / Double(n)
    var counts = [Int](repeating: 0, count: n * n)
    var sums = [Double](repeating: 0, count: n * n)
    var low = Double.infinity, high = -Double.infinity, error = 0.0
    for (i, value) in d.metres.enumerated() where value > 0 && value.isFinite {
      let x = ((Double(i % d.width) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
      let y = (d.lens.cy - (Double(i / d.width) + 0.5) / Double(d.height)) / d.lens.fy
      let ray = d.camera.padRotate([x, y, -1]) * Double(value)
      let a = d.camera.position + ray - centre
      guard abs(a.x) <= width, abs(a.z) <= width else { continue }
      let e = bound + 3 * d.relativeError * (ray * ray).sum().squareRoot()
      guard abs(a.y) + e <= 0.05 else { return nil }
      error = max(error, e)
      low = min(low, a.y)
      high = max(high, a.y)
      let col = min(n - 1, Int((a.x + width) / step))
      let row = min(n - 1, Int((a.z + width) / step))
      counts[row * n + col] += 1
      sums[row * n + col] += a.y
    }
    guard let minimum = counts.min(), minimum >= 2 else { return nil }
    let heights = zip(sums, counts).map { $0 / Double($1) }
    var slope = 0.0
    for i in heights.indices {
      let dx = heights[i % n == 0 ? i + 1 : i - 1] - heights[i]
      let dz = heights[i < n ? i + n : i - n] - heights[i]
      slope = max(slope, atan(hypot(dx, dz) / step))
    }
    return LandingSurface(source: source, centre: centre, halfWidth: width, error: error,
      slope: slope, relief: high - low, clearThrough: top, minimumReturns: minimum)
  }
}

private extension Pose {
  var isDownward: Bool {
    abs((rotation * rotation).sum() - 1) <= 1e-5 && padRotate([0, 0, -1]).y < -0.965
  }
  func padRotate(_ v: SIMD3<Double>) -> SIMD3<Double> {
    let q = rotation
    let u = SIMD3(q.x, q.y, q.z)
    func cross(_ a: SIMD3<Double>, _ b: SIMD3<Double>) -> SIMD3<Double> {
      [a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x]
    }
    return v + 2 * cross(u, v * q.w + cross(u, v))
  }
}
