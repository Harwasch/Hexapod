#if os(Linux)
import DroneKit
import Foundation

/// Optional simulated depth log for paired map replay. No aircraft images
/// or simulated truth enter the log. The explorer never reads it.
struct DepthRecord: Codable {
  let time, relative: Double
  let bound, texture: Double?
  let width, height: Int
  let metres: [Float]
  let camera: Pose
  let lens: Lens
  let ranges, confidence: [Float]?
  let poles: [Flat]

  init(_ d: DepthView) {
    time = d.time
    relative = d.relativeError
    bound = d.positionBound
    texture = d.texture
    width = d.width
    height = d.height
    metres = d.metres
    camera = d.camera
    lens = d.lens
    ranges = d.clearRanges?.metres
    confidence = d.clearRanges?.confidence
    poles = d.poles
  }

  var view: DepthView {
    var d = DepthView(
      time: time, width: width, height: height, metres: metres, lens: lens,
      camera: camera, relativeError: relative)
    d.positionBound = bound
    d.texture = texture
    d.poles = poles
    if let ranges, let confidence {
      d.clearRanges = ClearRanges(metres: ranges, confidence: confidence)
    }
    return d
  }

  private static let enabled = ProcessInfo.processInfo.environment["DRONE_DEPTH_LOG"] == "1"

  static func record(_ view: DepthView) {
    guard enabled, let data = try? JSONEncoder().encode(DepthRecord(view)) else { return }
    try? FileHandle.standardError.write(contentsOf: Data("depth ".utf8) + data + Data([10]))
  }
}
#endif
