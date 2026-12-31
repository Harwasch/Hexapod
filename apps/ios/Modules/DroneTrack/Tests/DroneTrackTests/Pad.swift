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
func ninthSpin(_ world: SimulatedWorld, arc: Bool = false) -> SpinScan {
  var scan =
    arc
    ? SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
    : world.spinScan(rgb: false, extended: true)
  func add(_ camera: Pose, bound: Double) {
    let t = Double(scan.keyframes.count) / 2
    var key = world.render(camera: camera, time: t, rgb: false)
    var d = world.phoneDepth(camera: camera, time: t)
    // Reserve the 6 cm marker for the explorer-only clearance rays.
    // The seven-view one-metre hand arc has its own 4 cm survey
    // requirement in addition to the receiver's pose uncertainty.
    if bound > 0 {
      d.positionBound = arc ? max(bound, d.positionBound ?? .infinity) : 0.06
    }
    key.depth = d
    scan.keyframes.append(key)
  }
  if arc {
    // Walk behind the pad, looking slightly down at the same facade.
    for i in -3...3 {
      let a = Double(i) * 0.22
      let p = world.launch.position + XYZ(sin(a), 0.86 + 0.04 * cos(a), cos(a))
      add(SimulatedWorld.pose(at: p, yaw: -0.28 * a, pitch: -0.17), bound: 0.04)
    }
    return scan
  }
  if world.home == 9 {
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
  for pass in 0..<3 {
    if pass == 2 { scan = ninthSpin(world, arc: true) }
    if pass == 1 { scan.keyframes.removeAll { $0.depth.positionBound == 0.06 } }
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    print(scan.keyframes.count, tracker.startCheck)
    var lockStart: Double?
    var previous: PoseEstimate?
    var longest = 0.0
    var locked = 0
    var worst = 0.0
    var readings = AircraftReadings(world: world)
    for (i, s) in frames.enumerated() {
      let luma = Array(bytes[i * size..<(i + 1) * size])
      let frame = CameraFrame(
        time: s.time, width: 480, height: 270, luma: luma, lens: SimulatedWorld.lens)
      let pose = tracker.track(frame, telemetry: readings.sample(s.telemetry))
      guard pose.usableLock, let body = pose.body else {
        lockStart = nil
        continue
      }
      if let old = previous, let prior = old.body,
        (0...0.5).contains(s.time - old.time), distance(body.position - prior.position) <= 0.05,
        abs((body.rotation * prior.rotation).sum()) >= cos(0.05)
      {
        if lockStart == nil { lockStart = s.time }
      } else {
        lockStart = s.time
      }
      previous = pose
      longest = max(longest, s.time - lockStart!)
      locked += 1
      let error = distance(body.position - s.truth)
      let bound = pose.positionBound(age: 0)
      worst = max(worst, error / bound)
      if i == 53 || error > bound {
        print("phone", i, "image", s.index, body.position, error, bound)
      }
      #expect(error <= bound, "phone frame \(i), encoded image \(s.index)")
    }
    #expect(tracker.startCheck.goodEnough)
    #expect(longest >= 0.2 && locked * 10 >= frames.count * 9)
    print(
      "ninth", "stationary seconds", longest, scan.keyframes.count, frames.count, "locked", locked,
      "worst ratio", worst)
  }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["PAD_OUT"] != nil))
func ninthPad() async throws {
  try await replayPad(DroneTracker(), ProcessInfo.processInfo.environment["PAD_OUT"]!)
}

private func walk(_ tracker: isolated DroneTracker) throws {
  let world = try SimulatedWorld(site: .property, seed: 2).launching(at: [20, 32.5])
  let scan = ninthSpin(world, arc: true)
  let profile = SimulatedWorld.profile
  try tracker.begin(scan: scan, profile: profile)
  #expect(tracker.startCheck.goodEnough)
  var receiver = AircraftReadings(world: world)
  receiver.enqueue(
    Telemetry(
      receivedAt: 0.90, flight: .grounded, motorsOn: false, height: 0, velocity: .zero,
      attitude: .zero,
      gimbalPitch: 0))
  let t = receiver.receive(at: 1)
  var picture = world.render(camera: world.launch, time: 1, rgb: false).picture
  let pose = tracker.track(picture, telemetry: t)
  #expect(pose.usableLock)
  #expect(
    distance((pose.body?.position ?? .init(repeating: .infinity)) - world.launch.position)
      <= pose.positionBound(age: 0))
  picture.time += 0.1
  #expect(!tracker.track(picture, telemetry: t).usableLock)
  for kind in 0...6 {
    var bad = scan
    for i in bad.keyframes.indices {
      switch kind {
      case 0: bad.keyframes[i] = scan.keyframes[0]
      case 1: bad.keyframes[i].depth.metres = bad.keyframes[i].depth.metres.map { $0 * 0.5 }
      case 2: bad.keyframes[i].picture.luma = Array(repeating: 120, count: 480 * 270)
      case 3: bad.keyframes[i].depth.positionBound = .nan
      case 4: bad.keyframes[i].depth.positionBound = nil
      case 5: bad.keyframes[i].depth.positionBound = 0.06
      default: bad.keyframes[i].depth.time += 5
      }
    }
    try? tracker.begin(scan: bad, profile: profile)
    #expect(!tracker.startCheck.goodEnough, "bad spin \(kind)")
    #expect(!tracker.track(picture, telemetry: t).usableLock)
  }
}

@Test func padArc() async throws {
  try await walk(DroneTracker())
}
