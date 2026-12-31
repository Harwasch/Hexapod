import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

private struct Received: Decodable {
  let index: Int
  let time: Double
  let telemetry: Telemetry
  let truth: XYZ
}

// Reconstruct F's ninth spin. The optional free-space rays used by
// the explorer are never consulted by the tracker.
private func ninthSpin(_ world: SimulatedWorld) -> SpinScan {
  var scan = world.spinScan(rgb: false, extended: true)
  func add(_ camera: Pose, bound: Double) {
    let t = Double(scan.keyframes.count) / 2
    var key = world.render(camera: camera, time: t, rgb: false)
    var d = world.depth(camera: camera, width: 96, height: 54, time: t)
    for j in d.metres.indices {
      let u = ((Double(j % 96) + 0.5) / 96 - 0.5) / d.lens.fx
      let v = ((Double(j / 96) + 0.5) / 54 - 0.5) / d.lens.fy
      if Double(d.metres[j]) * hypot(1, hypot(u, v)) > 5 { d.metres[j] = 0 }
    }
    d.relativeError = 0.008
    d.positionBound = bound
    key.depth = d
    scan.keyframes.append(key)
  }
  let start = world.launch.position + XYZ(0, 1, 0)
  for i in 0..<8 {
    let yaw = Double(i) * Double.pi / 4
    let forward = XYZ(sin(yaw), 0, -cos(yaw))
    let right = XYZ(cos(yaw), 0, sin(yaw))
    for offset in [-1.5, -0.5, 0.5, 1.5] {
      let p = start + XYZ(0, 0.97, 0) - forward * 3.5 + right * offset
      if !world.boxes.dropFirst().contains(where: {
        $0.intersects(from: start, to: p - XYZ(0, 1, 0), halfExtents: XYZ(0.32, 1, 0.32))
      }) {
        add(SimulatedWorld.pose(at: p, yaw: yaw, pitch: -0.32), bound: 0.04)
      }
    }
  }
  for i in 0...5 {
    let p = world.launch.position + XYZ(0.008, 1.205 - 0.24 * Double(i), 0.008)
    add(SimulatedWorld.pose(at: p, yaw: 0), bound: 0)
  }
  return scan
}

private func replayPad(_ tracker: isolated DroneTracker, _ path: String) throws {
  let world = try SimulatedWorld(site: .property, seed: 2).launching(at: [20, 32.5])
  var scan = ninthSpin(world)
  try #require(scan.keyframes.count == 72)
  let frames = try JSONDecoder().decode(
    [Received].self, from: Data(contentsOf: URL(fileURLWithPath: path + "/pad.json")))
  let bytes = try Data(contentsOf: URL(fileURLWithPath: path + "/pad.y"))
  let size = 480 * 270
  try #require(frames.count == 135 && bytes.count == frames.count * size)
  for fixedOnly in [false, true] {
    if fixedOnly { scan.keyframes.removeAll { $0.depth.positionBound != 0 } }
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    var locked = 0
    var worst = 0.0
    for (i, s) in frames.enumerated() {
      let luma = Array(bytes[i * size..<(i + 1) * size])
      let frame = CameraFrame(
        time: s.time, width: 480, height: 270, luma: luma, lens: SimulatedWorld.lens)
      let pose = tracker.track(frame, telemetry: s.telemetry)
      guard pose.usableLock, let body = pose.body else { continue }
      locked += 1
      let error = distance(body.position - s.truth)
      let bound = pose.positionBound(age: 0)
      worst = max(worst, error / bound)
      if i == 53 || error > bound {
        print("phone", i, "image", s.index, body.position, error, bound)
      }
      #expect(error <= bound, "phone frame \(i), encoded image \(s.index)")
    }
    print("ninth", scan.keyframes.count, frames.count, "locked", locked, "worst ratio", worst)
  }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["PAD_OUT"] != nil))
func ninthPad() async throws {
  try await replayPad(DroneTracker(), ProcessInfo.processInfo.environment["PAD_OUT"]!)
}
