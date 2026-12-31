import DroneKit
import Foundation

// Keep the old joined guard usable as a control. A concrete static member
// takes precedence over this protocol default on the landing guard.
private protocol LegacyReturnPricing {}
extension FlightGuardCore: LegacyReturnPricing {}
extension LegacyReturnPricing {
  static func returnPrice(travel: Double, landing: Double) -> Double {
    travel + max(20, landing)
  }
}

/// A proposal for this exposure only. The guard independently checks every
/// leg and the pad. Pass the values together, never points from an older fix.
public struct ExplorerHomeRoute: Sendable {
  public let time, travelSeconds, landingSeconds: Double
  public let points: [SIMD3<Double>]

  var proposal: Self? { (1...32).contains(points.count) ? self : nil }

  var total: Double {
    FlightGuardCore.returnPrice(travel: travelSeconds, landing: landingSeconds)
  }

  public func make<Route>(
    _ build: (Double, [SIMD3<Double>], Double, Double) -> Route
  ) -> Route {
    build(time, points, travelSeconds, landingSeconds)
  }
}

extension FlightBudget {
  static func price(
    path: [Point], pose: PoseEstimate, age: Double, map: Volume, profile: DroneProfile,
    landing: Double
  ) -> ExplorerHomeRoute? {
    guard !path.isEmpty, let body = pose.body, pose.usableLock, (0...0.5).contains(age),
      landing.isFinite, landing >= 0, let full = profile.fullStick,
      let brake = full.braking, brake.isFinite, brake > 0
    else { return nil }
    var from = body.position
    var travel = 0.0
    var points = [Point]()
    for point in path {
      guard point.sane else { return nil }
      let delta = point - from
      let distance = delta.length
      if distance == 0 { continue }
      let local = map.speedLimit(at: from, along: delta / distance)
      let cap = min(0.22, local, profile.speedCap, full.right, full.forward, full.up)
      let radius = pose.sweepBound(age: age, speed: cap, braking: brake, wind: profile.wind)
      let speed = pose.motionLimit(age: age, clearance: radius, travel: distance,
        braking: brake, cap: cap, wind: profile.wind)
      guard local.isFinite, speed > 0 else { return nil }
      travel += distance / speed + 2 + 0.35 + age + speed / brake
      points.append(point)
      from = point
    }
    guard travel.isFinite else { return nil }
    return ExplorerHomeRoute(time: pose.time, travelSeconds: travel,
      landingSeconds: max(touchdown, landing), points: points)
  }
}
