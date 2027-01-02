import DroneKit
import DroneTrack
import Foundation

@testable import DroneSimulated

// A prescribed camera path only. No aircraft commands or use of pose truth
// for registration. The body and the phone observe the very same geometry.
struct PadStudy {
  enum Setup: String, CaseIterable {
    case box, floor, crouch, both, reference, palm
    var raised: Bool { self == .box || self == .both }
    var low: Bool { self == .crouch || self == .both }
  }

  let setup: Setup
  let world: SimulatedWorld
  let ground: P
  let phase: Double

  init(site: String, seed: UInt64, setup: Setup) throws {
    guard (2...6).contains(seed), ["factory", "factory-centre", "home", "ranch"].contains(site)
    else { throw DroneFailure.refused("Pad trial") }
    self.setup = setup
    phase = Double(seed) * 1.31
    var scene = try Site(site, seed: seed).world
    let centre = scene.launch.position
    let floor = centre - P(0, SimulatedWorld.profile.halfExtents.y, 0)
    ground = floor
    if setup.raised {
      // Opaque 80 cm square support. Its base extends below the low side of sloping terrain.
      let box = SimBox(floor - P(0.4, 0.02, 0.4), floor + P(0.4, 0.70, 0.4), .oak, 0x9d7647)
      guard
        !scene.boxes.dropFirst().contains(where: {
          $0.intersects(from: floor, to: floor + P(0, 0.7, 0), halfExtents: P(0.4, 0, 0.4))
        })
      else { throw DroneFailure.refused("Box intersects scene") }
      scene.boxes.append(box)
      scene.launch.position.y += 0.70
    } else if setup == .palm {
      scene.launch.position.y = floor.y + 1.1 + 0.075 * Double(seed - 2)
    } else if setup == .reference {
      scene.launch.position.y = floor.y + 0.06
    }
    world = scene
  }

  // Matched to C's SpinComparison.swift at bb4b29dc7, kind 0.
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

  func capture() -> SpinScan {
    var scan = SpinScan(vertices: [], triangles: [], keyframes: [], launch: world.launch)
    func add(_ t: Double, _ yaw: Double, _ pitch: Double, _ offset: P, _ rate: Double) {
      let position =
        setup == .palm
        ? ground + offset
        : ground + P(0, world.launch.position.y - ground.y - (setup.raised ? 0.70 : 0), 0) + offset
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
          if Double(d.metres[j]) * hypot(1, hypot(u / phone.fx, v / phone.fy)) > 5 { d.metres[j] = 0 }
        }
      }
      let drift = 0.003 + t * 0.0007
      let delta = P(sin(phase), 0.3 * cos(0.7 * t + phase), cos(phase)) * drift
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
      let radius = 0.07 + 0.025 * sin(t * 3 + phase)
      let p = P(
        radius * sin(yaw) + 0.004 * t, 1.27 + 0.04 * cos(phase + t * 3),
        0.62 - radius * cos(yaw) + 0.003 * t)
      add(t, yaw, -0.06 + 0.05 * cos(phase + t), p, 0.436 * (1 + 0.21 * cos(2 * u + phase)))
    }
    var time = 14.4
    // Stop the knee bend 34 cm above the support, including on the box.
    for i in 1...6 {
      time += 0.35
      let p = P(
        0.06 + 0.016 * cos(phase + time),
        1.27 - Double(i) * (setup.raised ? (1.27 - 1.04) / 6 : 0.155), 0.10 + 0.03 * sin(time))
      if setup == .palm {
        let u = Double(i) / 6
        let offset = P(0.06, 1.27, 0.55) * (1 - u) + (world.launch.position - ground) * u
        add(time, 0, 0, offset, 0)
        continue
      }
      // Look down at the raised support once before facing forward.
      let tilt = setup.raised && i == 1 ? -1.35 : -0.04 + 0.02 * cos(time + phase)
      add(time, 0.015 * sin(time), tilt, p, 0.05)
    }
    if setup.low {
      // Allow a second to crouch beside the support. One 14.4 s
      // revolution, looking along the departure bearing at both ends.
      time += 1
      for i in 0...36 {
        let u = Double(i) * Double.pi / 18
        let yaw = u + 0.105 * (sin(2 * u + phase) - sin(phase))
        let height = 0.25 + 0.025 * sin(phase + time)
        add(
          time, yaw, 0,
          P(
            0.55 + 0.07 * sin(yaw), height - SimulatedWorld.profile.halfExtents.y,
            0.10 - 0.07 * cos(yaw)), 0.436 * (1 + 0.21 * cos(2 * u + phase)))
        time += 0.4
      }
    }
    return scan
  }

  // Assumed slow sway and hand tremor. Release at t=2 with zero
  // lateral offset, and the same vertical climb as the floor trials.
  func held(_ t: Double) -> (offset: P, yaw: Double, pitch: Double) {
    guard setup == .palm, t < 2 else { return (.zero, 0, 0) }
    let weight = min(1, (2 - t) * 4)
    let sway = sin(2.5 * t + phase)
    let shake = sin(2 * Double.pi * 7.3 * t + phase)
    let x = 0.022 * sway + 0.002 * shake
    let y = 0.009 * cos(3 * t + phase) + 0.0015 * shake
    return (
      P(x, y, -0.6 * x) * weight, (0.024 * sway + 0.005 * shake) * weight, 0.008 * shake * weight
    )
  }

  func palmScene(_ t: Double) -> SimulatedWorld {
    guard setup == .palm else { return world }
    var scene = world
    let p = world.launch.position + held(t).offset
    // Off-axis crouched operator, sleeve and forearm. The arm lowers
    // in 0.6 s. The person never appears in the preceding phone scan.
    let drop = min(1, max(0, (t - 2) / 0.6)) * 0.40
    scene.boxes.append(
      SimBox(
        p + P(-0.52, -0.94, -0.58), p + P(-0.28, -0.13 - drop, -0.34), .textile, 0x425666))
    scene.boxes.append(
      SimBox(
        p + P(-0.34, -0.19 - drop, -0.40), p + P(-0.10, -0.10 - drop, -0.19), .textile, 0x566c80))
    scene.boxes.append(
      SimBox(
        p + P(-0.14, -0.12 - drop, -0.21), p + P(0.04, -0.05 - drop, 0.03), .blank, 0xb98769))
    return scene
  }

  struct Frame: Codable {
    let i: Int
    let clear: Bool
    let height: Double
    let lock: Bool
    let error, bound: Double?
  }

  struct Run: Encodable {
    let positionWarning = PositionNotice.warning
    let target: Int
    let readings: String
    let start: String
    let spinSeconds: Double
    let initial: Double
    let frames: [Frame]
  }

  // Repeat a fresh prefix before each hold. A hold cannot improve a later
  // acquisition. Zero designates C's uninterrupted 100-picture ascent.
  func measure(_ tracker: isolated DroneTracker) throws {
    let scan = capture()
    for target in [0, 30, 60, 100, 130] {
      do {
        try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
      } catch DroneFailure.refused {
        if tracker.startCheck.goodEnough { throw DroneFailure.unsupported }
      }
      let top = target == 0 ? (setup == .palm ? 1.30 : 1.44) : Double(target) / 100
      let last = target == 0 ? 120 : 40 + (target + 3) / 4
      var clock = ScriptClock(world)
      var frames = [Frame]()
      for i in 0..<last {
        let t = Double(i) / 10
        let h = max(0, min(top, (t - 2) * 0.4))
        let grip = held(t)
        let camera = SimulatedWorld.pose(
          at: world.launch.position + P(0, h, 0) + grip.offset,
          yaw: grip.yaw, pitch: grip.pitch)
        let scene = palmScene(t)
        let clear =
          scene.clearance(at: camera.position, halfExtents: SimulatedWorld.profile.halfExtents) > 0
        var frame = scene.render(camera: camera, time: t + 0.25, rgb: false).picture
        expose(
          &frame, rate: (grip.yaw - held(t - 0.01).yaw) / 0.01,
          seed: UInt32(world.seed) * 1000 + UInt32(i))
        let sample = clock.at(i * 2) { t in
          let h = max(0, min(top, (t - 2) * 0.4))
          let rising = t >= 2 && h < top
          let motion = held(t)
          let v = (motion.offset - held(t - 0.05).offset) / 0.05
          let x = v.x * cos(motion.yaw) + v.z * sin(motion.yaw)
          let z = v.z * cos(motion.yaw) - v.x * sin(motion.yaw)
          return Telemetry(
            receivedAt: t, flight: t < 2 ? .grounded : rising ? .takingOff : .flying,
            motorsOn: t >= 2, height: h + motion.offset.y,
            velocity: P(x, v.y + (rising ? 0.4 : 0), z),
            attitude: [motion.pitch, motion.yaw, 0], gimbalPitch: 0)
        }
        let fix = tracker.track(frame, telemetry: sample)
        _ = tracker.takeDepth()
        frames.append(
          Frame(
            i: i, clear: clear, height: h, lock: fix.usableLock,
            error: fix.body.map { ($0.position - camera.position).norm },
            bound: fix.usableLock ? fix.positionBound(age: 0) : nil))
      }
      try emit(
        Run(
          target: target, readings: AircraftReadings.Mode.selected.rawValue,
          start: tracker.startCheck.rawValue,
          spinSeconds: scan.keyframes.last!.picture.time,
          initial: world.launch.position.y - ground.y, frames: frames))
    }
  }
}
