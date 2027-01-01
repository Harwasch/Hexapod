import DroneKit
import Foundation

/// Coordinates, photo and cost of a single observation. Deliberately not
/// Decodable. Neither a guide message nor a web tap supplies sensor evidence.
public struct SeenOpening: Sendable, Equatable {
  public enum Kind: String, Sendable { case door, gate, land }
  public let kind: Kind
  public let centre: SIMD3<Double>
  public let outward: SIMD2<Double>
  public let target: FoundArea
  public let picture: CameraFrame
  public let pictureMs: Int

  public var text: String {
    switch kind {
    case .door: "Scan the next room too?"
    case .gate: "Scan beyond the gate?"
    case .land: "Scan the next area too?"
    }
  }

  public init?(
    kind: Kind, centre: SIMD3<Double>, outward: SIMD2<Double>,
    target: FoundArea, picture: CameraFrame
  ) {
    guard (0...9e12).contains(picture.time), (16...8192).contains(picture.width),
      (16...8192).contains(picture.height), picture.luma.count == picture.width * picture.height,
      picture.lens.calibrated, abs((outward * outward).sum() - 1) < 0.0001,
      (centre * centre).sum() < 1e8, target.area.isValid, target.area.source == .found,
      target.area.contains([centre.x, centre.z]), (0..<1).contains(target.coverage),
      (0...100).contains(target.batteryPercent)
    else { return nil }
    self.kind = kind
    self.centre = centre
    self.outward = outward
    self.target = target
    self.picture = picture
    pictureMs = Int(picture.time * 1000)
  }
}

/// A request is not an admitted route. Keep the frozen wire identity after
/// dismissal without pinning the camera buffer for the whole flight.
public struct OpeningRequest: Equatable, Sendable {
  public enum State: String, Sendable { case waiting, cantFit, entered }
  public let questionID: String
  public let pictureMs: Int
  public let kind: SeenOpening.Kind
  let askedAt, acceptedAt: Double
  public let target: FoundArea
  let centre: SIMD3<Double>
  let outward: SIMD2<Double>
  public internal(set) var state: State = .waiting
}
