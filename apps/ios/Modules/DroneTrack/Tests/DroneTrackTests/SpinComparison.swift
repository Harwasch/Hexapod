import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

private struct Handheld {
  let world: SimulatedWorld
  let phase: Double
  var phone: Lens { Lens(fx: 0.61, fy: 0.61 * 16 / 9, cx: 0.5, cy: 0.5, calibrated: true) }

  // Assumptions, not a phone calibration. 8 ms exposure and 13 ms row
  // readout, first-order horizontal rotational flow at the local turn rate.
  func expose(_ frame: inout CameraFrame, rate: Double, seed: UInt32) {
    let w = frame.width
    var noise = seed
    let src = frame.luma
    let speed = Double(w) * frame.lens.fx * rate
    for y in 0..<frame.height {
      let skew = 0.013 * speed * (Double(y) / Double(frame.height) - 0.5)
      for x in 0..<w {
        let i = y * w + x
        let a = Int((skew - 0.004 * speed).rounded())
        let b = Int((skew + 0.004 * speed).rounded())
        noise = noise &* 1_664_525 &+ 1_013_904_223
        let j = y * w + max(0, min(w - 1, x + a))
        let k = y * w + max(0, min(w - 1, x + b))
        frame.luma[i] = UInt8(
          clamping: (Int(src[j]) + Int(src[k]) + 2 * Int(src[i])) / 4 + Int(noise >> 29) - 4)
      }
    }
  }

  func capture(_ kind: Int) -> SpinScan {
    var scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
    func add(_ t: Double, _ yaw: Double, _ pitch: Double, _ offset: XYZ, _ rate: Double) {
      let position = world.launch.position + offset
      let actual = SimulatedWorld.pose(at: position, yaw: yaw, pitch: pitch)
      var key = world.render(camera: actual, lens: phone, time: t, rgb: false)
      expose(&key.picture, rate: rate, seed: UInt32(t * 5000 + phase * 120))
      var d = world.depth(camera: actual, lens: phone, width: 96, height: 54, time: t)
      var bits = UInt32(t * 800 + phase * 500)
      for j in d.metres.indices {
        let u = (Double(j % 96) + 0.5) / 96 - 0.5
        let v = (Double(j / 96) + 0.5) / 54 - 0.5
        bits = bits &* 1_664_525 &+ 1_013_904_223
        let depth = Double(d.metres[j])
        if depth * hypot(1, hypot(u / phone.fx, v / phone.fy)) > 5 || depth < 0.25 || bits % 20 == 0
        {
          d.metres[j] = 0
        } else {
          d.metres[j] *= 1 + Float(Int(bits >> 24) - 128) / 8000
        }
      }
      let drift = 0.003 + t * 0.0007
      let delta = XYZ(sin(phase), 0.3 * cos(0.7 * t + phase), cos(phase)) * drift
      d.camera = SimulatedWorld.pose(
        at: position + delta, yaw: yaw + 0.00012 * t * cos(phase),
        pitch: pitch + 0.0008 * sin(t + phase))
      d.positionBound = 0.012 + 0.001 * t
      d.relativeError = 0.015
      key.depth = d
      scan.keyframes.append(key)
    }
    // One revolution about the person's feet. A 7 cm turn radius
    // approximates a phone turned almost in place.
    for i in 0...36 {
      let t = Double(i) * 0.4
      let u = Double(i) * Double.pi / 18
      let yaw = u + 0.105 * (sin(2 * u + phase) - sin(phase))
      let radius = (kind == 0 ? 0.07 : 0.53) + 0.025 * sin(t * 3 + phase)
      let p = XYZ(
        radius * sin(yaw) + 0.004 * t, 1.27 + 0.04 * cos(phase + t * 3),
        0.62 - radius * cos(yaw) + 0.003 * t)
      add(t, yaw, -0.06 + 0.05 * cos(phase + t), p, 0.436 * (1 + 0.21 * cos(2 * u + phase)))
    }
    var time = 14.4
    if kind == 2 {
      // One 90 cm step either side while holding the pad direction.
      for i in 1...16 {
        time += 0.35
        let x = 0.9 * sin(Double(i) * Double.pi / 8)
        add(
          time, -0.11 * x, -0.06 + 0.03 * sin(time),
          XYZ(x + 0.05, 1.23 + 0.055 * sin(phase + time * 5), 0.11 + 0.04 * cos(time)), 0.13)
      }
    }
    // Same final knee bend for all three, leaving a genuine height gap.
    for i in 1...6 {
      time += 0.35
      let p = XYZ(
        0.06 + 0.016 * cos(phase + time), 1.27 - Double(i) * 0.155, 0.10 + 0.03 * sin(time))
      add(time, 0.015 * sin(time), -0.04 + 0.02 * cos(time + phase), p, 0.05)
    }
    return scan
  }
}

private func compareSpin(
  _ tracker: isolated DroneTracker, _ phone: Handheld, _ kind: Int,
  _ site: String, _ seed: Int, _ log: FileHandle
) throws {
  let scan = phone.capture(kind)
  let world = phone.world
  do { try tracker.begin(scan: scan, profile: SimulatedWorld.profile) } catch DroneFailure.refused {
    #expect(!tracker.startCheck.goodEnough)
  }
  var pad = 0
  var climb = 0
  var ratios = [Double]()
  var worst = 0.0
  let s = tracker.survey
  let stats = [s.lidar, s.near, s.middle, s.far, s.bearings, s.step].map { String($0) }.joined(
    separator: ",")
  var readings = AircraftReadings(world: world)
  for i in 0..<120 {
    let t = Double(i) / 10
    let h = max(0, min(1.44, (t - 2) * 0.4))
    let camera = SimulatedWorld.pose(at: world.launch.position + XYZ(0, h, 0), yaw: 0)
    var frame = world.render(camera: camera, time: t, rgb: false).picture
    phone.expose(&frame, rate: 0, seed: UInt32(seed * 1000 + i))
    let sample = Telemetry(
      receivedAt: t, flight: i < 20 ? .grounded : (i < 56 ? .takingOff : .flying),
      motorsOn: i >= 20, height: h + 0.008, velocity: XYZ(0, i >= 20 && i < 56 ? 0.4 : 0, 0),
      attitude: .zero, gimbalPitch: 0, sourceOrder: UInt64(i))
    let cpu = cpuTime()
    let fix = tracker.track(frame, telemetry: readings.sample(sample))
    _ = tracker.takeDepth()
    worst = max(worst, cpuTime() - cpu)
    if fix.usableLock, let pose = fix.body {
      let e = distance(pose.position - camera.position)
      let bound = fix.positionBound(age: 0)
      #expect(e <= bound, "\(site) \(kind) \(seed) \(i)")
      ratios.append(e / bound)
      if i < 20 { pad += 1 } else { climb += 1 }
    }
  }
  ratios.sort()
  let row =
    "\(site),\(kind),\(seed),\(scan.keyframes.last!.picture.time),\(tracker.startCheck.rawValue),\(stats),\(pad),\(climb),\(ratios.last ?? -1),\(worst),"
    + ratios.map { String($0) }.joined(separator: " ") + "\n"
  try log.write(contentsOf: Data(row.utf8))
  print(row.split(separator: ",").prefix(15).joined(separator: ","))
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["SPINS"] != nil))
func handheldComparison() async throws {
  let env = ProcessInfo.processInfo.environment
  let path = try #require(env["SPINS"])
  try "site,kind,seed,seconds,start,lidar,near,mid,far,bearing,step,pad,ascent,worst,cpu,ratios\n"
    .write(toFile: path, atomically: true, encoding: .utf8)
  let log = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
  defer { try? log.close() }
  try log.seekToEnd()
  for seed in 2..<(2 + (Int(env["COUNT"] ?? "5") ?? 5)) {
    for site in ["aisle", "centre", "ranch", "home"] {
      let world: SimulatedWorld
      let factory = SimulatedWorld(site: .factory, seed: UInt64(seed))
      switch site {
      case "aisle": world = try factory.launching(at: [2, -5])
      case "centre": world = factory
      case "ranch":
        world = try SimulatedWorld(site: .property, seed: UInt64(seed)).launching(at: [20, 32.5])
      default: world = SimulatedWorld(home: 1, seed: UInt64(seed))
      }
      for kind in 0...2 {
        try await compareSpin(
          DroneTracker(), Handheld(world: world, phase: Double(seed) * 1.31), kind, site, seed, log)
      }
    }
  }
}
