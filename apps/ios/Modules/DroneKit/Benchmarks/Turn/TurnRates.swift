import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

// Prescribed motion. The tracker receives camera output and aircraft observations,
// never the position used for scoring. Run with the local test harness beside this file.
@Test func turnRates() async throws {
  let world = SimulatedWorld(home: 2, seed: 2)
  var spin = world.spinScan(extended: true)
  // Lower the phone to the pad, as in the simulated sortie.
  for i in 0...5 {
    let p = world.launch.position + P(0.008, 1.205 - 0.24 * Double(i), 0.008)
    let view = SimulatedWorld.pose(at: p, yaw: 0)
    let time = Double(spin.keyframes.count) / 2
    var frame = world.render(camera: view, time: time)
    var depth = world.depth(camera: view, time: time)
    for j in depth.metres.indices {
      let x = (Double(j % 96) + 0.5) / 96 - 0.5
      let y = (Double(j / 96) + 0.5) / 54 - 0.5
      let r = hypot(x / depth.lens.fx, y / depth.lens.fy)
      if Double(depth.metres[j]) * hypot(1, r) > 5 { depth.metres[j] = 0 }
    }
    depth.relativeError = 0.008
    depth.positionBound = 0
    frame.depth = depth
    spin.keyframes.append(frame)
  }
  let centre = world.launch.position + P(0, 1.28, 0)
  for dim in [false, true] {
    for rate in [0.0, 0.04, 0.054, 0.10, 0.20, 0.217, 0.40] {
      let tracker = DroneTracker()
      try await tracker.begin(scan: spin, profile: SimulatedWorld.profile)
      var camera = try VirtualCamera(seed: world.seed)
      var peak = 0.0, error = 0.0, bound = 0.0
      var locks = 0
      for tick in -52..<100 {
        let time = 281 + Double(tick) / 10
        let angle = rate * Double(max(0, tick + 1)) / 10
        let height = 0.04 * Double(min(32, max(0, tick + 42)))
        let body = SimulatedWorld.pose(at: world.launch.position + P(0, height, 0), yaw: angle)
        let image = world.render(camera: body, time: time)
        let (picture, sensor) = try camera.expose(image, dim: dim && tick >= 0)
        let motion = Telemetry(receivedAt: time, flight: height == 0 ? .grounded : .flying,
          motorsOn: height > 0, batteryPercent: 90, height: height,
          velocity: [0, height > 0 && height < 1.28 ? 0.4 : 0, 0], attitude: [0, angle, 0], gimbalPitch: 0)
        let pose = await tracker.track(picture, telemetry: motion)
        if tick == -1 { #expect(pose.usableLock) }
        guard tick >= 0 else { continue }
        peak = max(peak, sensor.smearPixels)
        guard pose.usableLock, let p = pose.body?.position else { continue }
        locks += 1
        error = max(error, (p - centre).norm)
        bound = max(bound, pose.positionBound(age: 0.15))
      }
      print("rate-test dim=\(dim) rate=\(rate) peakPx=\(peak) locks=\(locks) peakM=\(error) boundM=\(bound)")
    }
  }
}
