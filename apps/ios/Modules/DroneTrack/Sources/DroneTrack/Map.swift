import DroneKit
import Foundation

/// A planning hint in the spin coordinate system. Never a clearance proof.
/// Range and quality describe the likelihood of matching the original patch.
public struct TrackingLandmark: Sendable {
  public let position: SIMD3<Double>
  public let viewpoint: SIMD3<Double>
  public let viewRange: ClosedRange<Double>
  public let quality: Double
  public let poseError: Double
  public let fixed: Bool
}

public struct TrackingForecast: Sendable {
  public let landmarks: [TrackingLandmark]
  public let regions: Int
  public let spinVisible: Bool
  public let likelyToHold: Bool
}

/// Planning estimate only. Re-entering a spin view can make relocalisation
/// possible. It cannot reduce the live or predicted bound without a fix.
public struct PathForecast: Sendable {
  public let distance: Double
  public let positionBound: Double
  public let spinVisible: Bool
  public let likelyToHold: Bool
}
