import DroneKit
import DroneSimulated
import DroneTrack
import Foundation

/// Simulated phone time starts with the first spin image. It never consumes
/// aircraft battery. Only measured phone frames go to the tracker and map.
struct ScanPerson: Encodable {
  enum Policy: String, Encodable { case follow, ignore, move }

  struct Event: Encodable {
    let check, prompt, action: String
    let asked, reacted, finished: Double
    let from, to: P
    let frames: Int
    let padFrom, padTo: P?
  }

  private enum CodingKeys: CodingKey { case policy, events, ready }

  let policy: Policy
  private(set) var events = [Event]()
  private(set) var ready = false
  private var time: Double
  private var position: P
  private var random: UInt64
  private var lifted = false
  private var scanStart = 0.0

  init(policy: Policy, world: SimulatedWorld, time: Double) {
    self.policy = policy
    self.time = time
    // Site.spin ends with the phone just above the pad, facing -Z.
    position = world.launch.position + P(0.008, 0.005, 0.008)
    random = world.seed
  }

  private mutating func draw() -> UInt64 {
    random = random &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
    return random >> 32
  }

  // Simulated sites have rectangular floors and a constant grade. Sweep
  // the whole person between endpoints, including on a mistaken step.
  static func walkable(_ world: SimulatedWorld, from a: P, to b: P) -> Bool {
    guard let floor = world.boxes.first else { return false }
    let half = P(0.25, 0.9, 0.25)
    func centre(_ p: P) -> P {
      P(p.x, world.groundHeight(x: p.x) + half.y, p.z)
    }
    for p in [a, b] {
      guard p.x >= floor.low.x + half.x, p.x <= floor.high.x - half.x,
        p.z >= floor.low.z + half.z, p.z <= floor.high.z - half.z
      else { return false }
    }
    return !world.boxes.dropFirst().contains {
      $0.intersects(from: centre(a), to: centre(b), halfExtents: half)
    }
  }

  // Carry the pad back from the original view, or to the side when blocked.
  // Pick the first walkable, physically valid site before taking any pictures.
  private mutating func relocate(in world: SimulatedWorld, scan: inout SpinScan) -> String {
    let pad = world.launch.position
    guard Self.walkable(world, from: position, to: pad) else { return "pad blocked" }
    let offsets: [SIMD2<Double>] = [[0, 1.5], [-1.5, 0], [1.5, 0], [0, -1.5]]
    for delta in offsets {
      let spot = SIMD2(pad.x, pad.z) + delta
      guard let next = try? world.launching(at: spot),
        Self.walkable(world, from: pad, to: next.launch.position)
      else { continue }
      // 1 m/s, a second each to pick up and put down. A fresh standard
      // phone spin plus lowering takes 15.5 s at the original 2 Hz.
      let start = time + hypot(position.x - pad.x, position.z - pad.z)
        + hypot(delta.x, delta.y) + 2
      guard start + 15.5 <= 60 else { return "timeout" }
      let fresh = Site.lowerPhone(in: next, after: next.spinScan())
      guard let end = fresh.keyframes.last?.picture.time, start + end <= 60 else {
        return "timeout"
      }
      scan = fresh
      scanStart = start
      time = start + end
      position = next.launch.position + P(0.008, 0.005, 0.008)
      lifted = false
      return "Move pad"
    }
    return "pad blocked"
  }

  mutating func respond(
    check: DroneTracker.StartCheck, step: DroneTracker.SpinStep?,
    world: SimulatedWorld, scan: inout SpinScan
  ) -> Bool {
    let from = position, asked = time, count = scan.keyframes.count
    let pad = scan.launch.position
    var reacted = time
    var action = "ready"
    defer {
      let moved = scan.launch.position != pad
      events.append(Event(
        check: check.rawValue, prompt: step?.rawValue ?? check.rawValue, action: action,
        asked: asked, reacted: reacted, finished: time, from: from, to: position,
        frames: scan.keyframes.count - (moved ? 0 : count),
        padFrom: moved ? pad : nil, padTo: moved ? scan.launch.position : nil))
    }
    ready = check.goodEnough
    if ready { return false }
    guard policy != .ignore else {
      action = "ignored"
      return false
    }
    reacted = min(60, time + Double(6 + draw() % 7) / 10)
    time = reacted
    if step == .relocate && policy == .move {
      action = relocate(in: world, scan: &scan)
      if action == "Move pad" { return true }
      time = 60
      return false
    }
    guard let step, step != .relocate else {
      action = step == .relocate ? "pad fixed" : "no step"
      time = 60
      return false
    }
    // One ordinary side step per instruction. Reassess the accumulated
    // scan even if the person went the wrong way (one draw in eight).
    var dx = step == .left ? -0.45 : 0.45
    if draw() % 8 == 0 { dx = -dx }
    let target = position + P(dx, world.slope * dx, 0)
    let duration = lifted ? 1.0 : 3.0
    guard time + duration <= 60 else {
      action = "timeout"
      time = 60
      return false
    }
    guard Self.walkable(world, from: position, to: target) else {
      action = "blocked"
      time += 1
      return true
    }
    action = dx < 0 ? "Step left" : "Step right"
    // Raise the phone once at 0.55 m/s, then keep it level in the
    // launch direction. Sample actual phone LiDAR at the spin cadence.
    func capture(_ p: P, _ t: Double) -> SpinScan.Keyframe {
      let view = SimulatedWorld.pose(at: p, yaw: 0)
      var frame = world.render(camera: view, time: t)
      frame.depth = world.phoneDepth(camera: view, time: t)
      return frame
    }
    if !lifted {
      for _ in 0..<4 {
        position.y += 0.275
        time += 0.5
        scan.keyframes.append(capture(position, time - scanStart))
      }
      lifted = true
    }
    for _ in 0..<2 {
      position += P(dx, world.slope * dx, 0) / 2
      time += 0.5
      scan.keyframes.append(capture(position, time - scanStart))
    }
    return true
  }

  static func prepare(
    _ site: Site, policy: Policy, tracker: isolated DroneTracker, profile: DroneProfile
  ) throws -> (SpinScan, ScanPerson) {
    var scan = site.spin()
    var world = site.world
    if site.passage == .doorway { world.closeDoor() }
    guard let last = scan.keyframes.last, (0...60).contains(last.picture.time) else {
      throw DroneFailure.refused("Invalid initial phone scan")
    }
    var person = ScanPerson(policy: policy, world: world, time: last.picture.time)
    repeat {
      if scan.launch != world.launch {
        let p = scan.launch.position
        world = try world.launching(at: [p.x, p.z])
      }
      do {
        try tracker.begin(scan: scan.padSpin, profile: profile)
      } catch DroneFailure.refused where tracker.spinStep != nil {
        // A refused spin can still give the next direction.
      }
    } while person.respond(
      check: tracker.startCheck, step: tracker.spinStep, world: world, scan: &scan)
    return (scan, person)
  }
}
