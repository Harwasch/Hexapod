import Capture
import DroneKit
import Foundation

enum DroneArchive {
  /// The concatenated movie keeps each clip's own PTS intervals. Pose timestamps on disk
  /// follow that movie, including after a long battery swap.
  static func frames(matches: [FrameMatch], times: [Double], width: Int, height: Int, lens: Lens)
    throws -> [CaptureFrame]
  {
    guard lens.calibrated, lens.usable, (1...8192).contains(width), (1...8192).contains(height),
      matches.count == times.count, times.first == 0,
      zip(times, times.dropFirst()).allSatisfy({ $0 < $1 }),
      times.last?.isFinite == true
    else { throw DroneImportError.invalidMedia }
    let w = Double(width)
    let h = Double(height)
    return try matches.enumerated().map { i, match in
      let camera = match.sample.camera
      guard camera.sound else { throw DroneImportError.invalidLog }
      let x = camera.rotateRay(World(1, 0, 0))
      let y = camera.rotateRay(World(0, 1, 0))
      let z = camera.rotateRay(World(0, 0, 1))
      let p = camera.position
      return CaptureFrame(
        index: i, timestamp: times[i],
        transform: [x.x, y.x, z.x, p.x, x.y, y.y, z.y, p.y, x.z, y.z, z.z, p.z, 0, 0, 0, 1],
        intrinsics: [lens.fx * w, 0, lens.cx * w, 0, lens.fy * h, lens.cy * h, 0, 0, 1],
        imageWidth: width, imageHeight: height, trackingState: "normal")
    }
  }

  static func publish(
    root: URL, movie: URL, frames: [CaptureFrame], device: String, simulated: Bool
  ) throws {
    let fm = FileManager.default
    let bundle = root.appendingPathComponent(UUID().uuidString)
    let archive = root.appendingPathComponent(UUID().uuidString)
    defer {
      try? fm.removeItem(at: bundle)
      try? fm.removeItem(at: archive)
    }
    let writer = try CaptureBundleWriter(
      directory: bundle, device: (simulated ? "Simulated " : "") + device)
    try fm.linkItem(at: movie, to: bundle.appendingPathComponent("rgb.mov"))
    for frame in frames { try writer.append(frame) }
    _ = try writer.finish()
    try CaptureArchive.write(bundle: bundle, to: archive)
    try fm.moveItem(at: archive, to: root.appendingPathComponent("capture.hexcap"))
  }
}
