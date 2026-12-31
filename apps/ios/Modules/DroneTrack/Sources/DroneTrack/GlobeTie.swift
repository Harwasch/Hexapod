import DroneKit
import Foundation

/// An ellipsoidal WGS84 fix. Degrees, metres and monotonic phone time.
/// The horizontal and vertical errors are separate one-sigma estimates.
public struct GPSMeasurement: Sendable, Equatable {
  public let time, latitude, longitude, altitude, horizontalError, verticalError: Double

  public init?(
    time: Double, latitude: Double, longitude: Double, altitude: Double,
    horizontalError: Double, verticalError: Double
  ) {
    guard time.isFinite, time >= 0, abs(latitude) <= 90, abs(longitude) <= 180,
      abs(altitude) < 100_000, horizontalError > 0, horizontalError.isFinite,
      verticalError > 0, verticalError.isFinite
    else { return nil }
    self.time = time
    self.latitude = latitude
    self.longitude = longitude
    self.altitude = altitude
    self.horizontalError = horizontalError
    self.verticalError = verticalError
  }

  fileprivate var earth: SIMD3<Double> {
    let lat = latitude * .pi / 180
    let lon = longitude * .pi / 180
    let n = GlobeTie.primeVertical(lat)
    let r = (n + altitude) * cos(lat)
    return SIMD3(r * cos(lon), r * sin(lon), (n * (1 - GlobeTie.e2) + altitude) * sin(lat))
  }
}

/// Coordinates and uncertainty of a georeferenced position in the spin.
/// A map fence must allow for this uncertainty in addition to tracking error.
public struct SpinPosition: Sendable {
  public let position: SIMD3<Double>
  public let horizontalError, verticalError: Double
}

/// Surveyed correspondence between a spin and a local tangent frame.
/// Heading is the true bearing of spin -Z, clockwise from north in radians.
/// A single GPS position cannot determine heading.
public struct GlobeTie: Sendable {
  public let origin: GPSMeasurement
  public let spinOrigin: SIMD3<Double>
  public let heading, headingError: Double
  private let right, up, back: SIMD3<Double>
  fileprivate static let e2 = 0.0066943799901413165

  fileprivate static func primeVertical(_ latitude: Double) -> Double {
    6_378_137 / sqrt(1 - e2 * sin(latitude) * sin(latitude))
  }

  public init?(
    origin: GPSMeasurement, spinOrigin: SIMD3<Double>, heading: Double, headingError: Double
  ) {
    guard (spinOrigin * spinOrigin).sum() < 1e8, abs(heading) <= 2 * .pi,
      (0...Double.pi).contains(headingError)
    else { return nil }
    self.origin = origin
    self.spinOrigin = spinOrigin
    self.heading = heading
    self.headingError = headingError
    let lat = origin.latitude * .pi / 180
    let lon = origin.longitude * .pi / 180
    let east = SIMD3(-sin(lon), cos(lon), 0)
    let north = SIMD3(-sin(lat) * cos(lon), -sin(lat) * sin(lon), cos(lat))
    right = east * cos(heading) - north * sin(heading)
    back = -east * sin(heading) - north * cos(heading)
    up = SIMD3(cos(lat) * cos(lon), cos(lat) * sin(lon), sin(lat))
  }

  /// Anchor error is common to every fix. It does not average away.
  public func horizontalError(at position: SIMD3<Double>) -> Double {
    let d = position - spinOrigin
    guard (d * d).sum() <= 1e8 else { return .infinity }
    return hypot(origin.horizontalError, headingError * hypot(d.x, d.z))
  }

  public func locate(_ fix: GPSMeasurement) -> SpinPosition? {
    let d = fix.earth - origin.earth
    guard (d * d).sum() <= 1e8 else { return nil }
    let p = spinOrigin + SIMD3((d * right).sum(), (d * up).sum(), (d * back).sum())
    return SpinPosition(
      position: p, horizontalError: hypot(horizontalError(at: p), fix.horizontalError),
      verticalError: hypot(origin.verticalError, fix.verticalError))
  }

  public func globe(position: SIMD3<Double>, time: Double, error: Double) -> GPSMeasurement? {
    guard error.isFinite, error >= 0 else { return nil }
    let d = position - spinOrigin
    guard (d * d).sum() <= 1e8 else { return nil }
    let xyz = origin.earth + right * d.x + up * d.y + back * d.z
    let radius = hypot(xyz.x, xyz.y)
    var lat = atan2(xyz.z, radius * (1 - Self.e2))
    for _ in 0..<6 {
      lat = atan2(xyz.z + Self.e2 * Self.primeVertical(lat) * sin(lat), radius)
    }
    let height =
      radius * cos(lat) + xyz.z * sin(lat) - 6_378_137 * sqrt(1 - Self.e2 * sin(lat) * sin(lat))
    return GPSMeasurement(
      time: time, latitude: lat * 180 / .pi, longitude: atan2(xyz.y, xyz.x) * 180 / .pi,
      altitude: height, horizontalError: hypot(horizontalError(at: position), error),
      verticalError: hypot(origin.verticalError, error))
  }
}

// Take a fix only once. Require two fresh, mutually plausible observations
// after a gap or jump. The visual estimator independently gates innovation.
struct GPSStream {
  var last: GPSMeasurement?
  var pending: GPSMeasurement?

  mutating func observe(_ fix: GPSMeasurement) {
    guard fix.time > (last?.time ?? -.infinity) else { return }
    defer { last = fix }
    pending = nil
    guard let old = last, fix.time - old.time <= 2, fix.horizontalError <= 20,
      let basis = GlobeTie(origin: old, spinOrigin: .zero, heading: 0, headingError: 0),
      let point = basis.locate(fix)
    else { return }
    let delta = point.position
    guard hypot(delta.x, delta.z) < 2.5 * (fix.time - old.time) + min(3 * point.horizontalError, 2),
      abs(delta.y) < 2 * (fix.time - old.time) + min(3 * point.verticalError, 3)
    else { return }
    pending = fix
  }

  mutating func take(at time: Double, tie: GlobeTie?) -> SpinPosition? {
    guard let fix = pending, fix.time <= time else { return nil }
    pending = nil
    guard time - fix.time <= 0.25 else { return nil }
    return tie?.locate(fix)
  }
}

extension SpinPosition {
  // A single corrupted but numerically plausible fix has bounded influence.
  // Treat axes separately, gate at three combined standard deviations, and
  // retain the visual uncertainty floor because nearby fixes share bias.
  func correction(from body: SIMD3<Double>, error: Double) -> SIMD3<Double> {
    let d = position - body
    let radius = hypot(d.x, d.z)
    let horizontal = hypot(error, horizontalError)
    let vertical = hypot(error, verticalError)
    guard error > 0, error.isFinite, horizontalError > 0, verticalError > 0,
      radius < min(3 * horizontal, 3), abs(d.y) < min(3 * vertical, 3)
    else { return .zero }
    let h = min(0.20, pow(error / horizontal, 2), 0.02 / max(radius, 0.001))
    let v = min(0.10, pow(error / vertical, 2), 0.01 / max(abs(d.y), 0.001))
    return d * SIMD3(h, v, h)
  }
}

/// Intersect a large visual error ball with an independent receiver ball.
/// Keep the optical centre. By the triangle inequality its distance from
/// truth is bounded by the full receiver radius plus their separation.
/// Never feed this external constraint back into the relative map.
struct ReceiverRadius {
  private var last: (time: Double, innovation: SIMD3<Double>)?
  private var recent: (time: Double, fix: SpinPosition)?

  mutating func limit(
    _ pose: PoseEstimate, fix: SpinPosition?, stamp: Double?, speedCap: Double
  ) -> PoseEstimate {
    guard pose.usableLock, pose.source == .camera, let p = pose.body?.position,
      speedCap.isFinite, speedCap > 0
    else { return pose }
    func norm(_ v: SIMD3<Double>) -> Double { sqrt((v * v).sum()) }
    if let fix, let stamp, (0...0.25).contains(pose.time - stamp),
      stamp > (last?.time ?? -.infinity)
    {
      let innovation = fix.position - p
      let sigma = hypot(fix.horizontalError, fix.verticalError)
      // Two packets on the same side of a receiver jump can agree with
      // each other. Also check against the last camera-relative residual.
      let stepOK =
        last.map {
          norm(innovation - $0.innovation) <= 2 + min(2, 0.15 * (stamp - $0.time))
        } ?? true
      guard stepOK, sigma.isFinite, sigma > 0,
        norm(innovation) <= min(12, 3 * (sigma + pose.error) + speedCap * (pose.time - stamp))
      else {
        recent = nil
        return pose
      }
      last = (stamp, innovation)
      recent = (stamp, fix)
    }
    guard let recent, (0...0.25).contains(pose.time - recent.time),
      pose.velocity != nil, pose.error > 0.5
    else { return pose }
    let point = recent.fix
    let travel = speedCap * (pose.time - recent.time)
    let receiver = max(0.5, hypot(point.horizontalError, point.verticalError))
    let sigma = receiver + (travel + norm(point.position - p)) / 3
    guard sigma < pose.error else { return pose }
    var aided = pose
    aided.source = .gps
    aided.camera = nil
    aided.error = sigma
    return aided
  }
}
