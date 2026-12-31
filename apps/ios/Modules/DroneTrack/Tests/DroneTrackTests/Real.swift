import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// TUM RGB-D Freiburg1 XYZ. First second of RGB-D only for initialization.
// Subsequent depth and ground truth are withheld from the tracker.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TRACK_TUM"] != nil))
func freiburgXYZ() async throws {
  try await replayRGBD(DroneTracker())
}

// Keep the RGB-D arrays and SIMD ground truth on the synchronous
// stack. Only the small entry point crosses the actor boundary.
private func replayRGBD(_ tracker: isolated DroneTracker) throws {
  let file = try FileHandle(
    forReadingFrom: URL(fileURLWithPath: ProcessInfo.processInfo.environment["TRACK_TUM"]!))
  defer { try? file.close() }
  let lens = Lens(
    fx: 517.3 / 640, fy: 516.5 / 480, cx: 319.1 / 640, cy: 255.8 / 480, calibrated: true)
  let n = 480 * 360
  var index = 0
  var keys = [SpinScan.Keyframe]()
  var log = FlightLog()
  let trainingOnly = ProcessInfo.processInfo.environment["TRAIN_ONLY"] != nil
  var training = DepthScore()
  var heldOut = DepthScore()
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
        try tracker.begin(scan: Room.scan(keys), profile: profile)
      }
      // The handheld sensor looks down at a desk. Model a fixed 45° mount
      // so a tilted camera does not imply an inverted aircraft.
      let mount = Telemetry(receivedAt: f.time, flight: .unknown, gimbalPitch: -Double.pi / 4)
      let start = log.depths.count
      let previous = log.maps
      log.run(tracker, view, mount)
      if log.maps > previous {
        let stats = tracker.mapStats
        let a = try #require(stats)
        let budget = [
          a.commonVariance, a.motionVariance, a.stereoVariance, a.edgeVariance, a.footprintVariance,
        ]
        if index < 540 {
          training.add(log, start, budget)
        } else {
          heldOut.add(log, start, budget)
        }
      }
    }
    index += 1
    if trainingOnly && index == 540 { break }
  }
  training.check("train")
  if !trainingOnly {
    #expect(index == 796)
    heldOut.check("held out")
  }
  try log.report("freiburg")
  #expect(log.confident > log.ms.count / 2)
  #expect(log.worst <= 0.2)
}

// Score the same pixel residuals as FlightLog. Never discard a bad
// comparison, including a point straddling a depth discontinuity.
private struct DepthScore {
  var count = 0, maps = 0, precise = 0, usable = 0, usablePixels = 0
  var actual = 0.0, claimed = 0.0, worst = 0.0
  var over = 0
  var parts = Array(repeating: 0.0, count: 5)
  mutating func add(_ log: FlightLog, _ first: Int, _ budget: [Double]) {
    maps += 1
    guard first < log.depths.count else { return }
    let sigma = log.depthClaims[first]
    #expect(abs(budget.reduce(0, +) - sigma * sigma) < 1e-10)
    for i in parts.indices { parts[i] += budget[i] * Double(log.depths.count - first) }
    if sigma <= 0.10 { precise += 1 }
    if sigma <= 0.25 {
      usable += 1
      usablePixels += log.depths.count - first
    }
    var square = 0.0
    for i in first..<log.depths.count {
      square += log.depths[i] * log.depths[i]
      claimed += log.depthClaims[i] * log.depthClaims[i]
      count += 1
    }
    actual += square
    let rms = sqrt(square / Double(log.depths.count - first))
    worst = max(worst, rms)
    if rms > sigma {
      print("excess", maps, log.depths.count - first, rms, sigma, log.depths[first...].max()!)
      over += 1
    }
  }
  func check(_ name: String) {
    print(
      "real", name, "maps", maps, "within 25%", usable, "within 10%", precise, "pixels", count,
      usablePixels, "RMS", sqrt(actual / Double(count)), sqrt(claimed / Double(count)),
      "views over", over, "worst", worst)
    print(
      "real", name, "variance % common motion stereo edge footprint",
      parts.map { 100 * $0 / claimed })
    #expect(maps > 0 && usable > 0 && count > 0)
    #expect(actual <= claimed)
    #expect(over == 0)
  }
}
