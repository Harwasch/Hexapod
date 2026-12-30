import DroneKit
import DroneTrack
import Foundation
import Testing

// TUM RGB-D Freiburg1 XYZ. First second of RGB-D only for initialization.
// Subsequent depth and ground truth are withheld from the tracker.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TRACK_TUM"] != nil))
func freiburgXYZ() async throws {
  let file = try FileHandle(
    forReadingFrom: URL(fileURLWithPath: ProcessInfo.processInfo.environment["TRACK_TUM"]!))
  defer { try? file.close() }
  let lens = Lens(
    fx: 517.3 / 640, fy: 516.5 / 480, cx: 319.1 / 640, cy: 255.8 / 480, calibrated: true)
  let n = 480 * 360
  var index = 0
  var keys = [SpinScan.Keyframe]()
  let tracker = DroneTracker()
  var log = FlightLog()
  while let record = try file.read(upToCount: 64 + n * 5) {
    try #require(record.count == 64 + n * 5)
    let t = record.prefix(64).withUnsafeBytes { Array($0.bindMemory(to: Double.self)) }
    // Camera axes x-right y-down z-forward to ARKit. Rotate the z-up room
    // about x so height maps to world y.
    let s = sqrt(0.5)
    let q = SIMD4<Double>(
      (t[7] + t[4]) * s, (t[6] - t[5]) * s, (-t[5] - t[6]) * s, (-t[4] + t[7]) * s)
    let camera = Pose(position: [t[1], t[3], -t[2]], rotation: q)
    let f = CameraFrame(
      time: t[0], width: 480, height: 360, luma: Array(record[64..<64 + n]), lens: lens)
    let z = record.suffix(n * 4).withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
    let view = SpinScan.Keyframe(
      picture: f,
      depth: DepthView(
        time: t[0], width: 480, height: 360, metres: z, lens: lens, camera: camera,
        relativeError: 0.02))
    if index < 30 {
      if index % 5 == 4 { keys.append(view) }
    } else {
      if index == 30 {
        var profile = Room.profile
        profile.lens = lens
        try await tracker.begin(scan: Room.scan(keys), profile: profile)
      }
      // The handheld sensor looks down at a desk. Model a fixed 45° mount
      // so a tilted camera does not imply an inverted aircraft.
      let mount = Telemetry(receivedAt: f.time, flight: .unknown, gimbalPitch: -Double.pi / 4)
      await log.run(tracker, view, mount)
    }
    index += 1
  }
  try log.report("freiburg")
  #expect(log.confident > log.ms.count / 2)
  #expect(log.worst <= 0.2)
}
