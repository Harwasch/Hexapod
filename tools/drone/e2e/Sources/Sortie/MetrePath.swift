import DroneKit
import DroneSimulated
import DroneTrack
import Foundation

// Prescribed camera paths measure the visual system even on a site where
// launch is refused. They never submit a wish or feed truth into a tracker.
struct MetrePath {
  let world: SimulatedWorld
  let door: Bool
  init(_ site: Site) throws {
    guard site.passage == .doorway || site.world.home == 9 else { throw DroneFailure.unsupported }
    door = site.passage == .doorway
    world = site.world
  }

  func position(_ t: Double) -> P {
    if door { return Passage.doorway.view(world, at: t).position }
    func ramp(_ start: Double, _ length: Double) -> Double {
      let x = max(0, min(1, (t - start) / length))
      return x * x * (3 - 2 * x)
    }
    // Cross the east barn's facade on the outside. The path stays 2.5 m off the wall.
    return world.launch.position + P(4 * ramp(4, 10), 1.19 * ramp(1, 2), 0)
  }

  func rate(_ t: Double) -> P { (position(t + 0.001) - position(t - 0.001)) / 0.002 }

  private func source(_ t: Double) -> Telemetry {
    Telemetry(
      receivedAt: t + 0.25, flight: t < 1 ? .grounded : t < 3 ? .takingOff : .flying,
      motorsOn: t >= 1, batteryPercent: 100 - max(0, t) / 7.2,
      height: position(t).y - world.launch.position.y,
      velocity: (position(t) - position(t - 0.05)) / 0.05, attitude: .zero, gimbalPitch: 0)
  }
  struct Reading: Encodable {
    let stamp: Double
    let lock: Bool
    let body: Pose?
    let rate: P?
    let velocityError, bound: Double?
    init(_ p: PoseEstimate) {
      stamp = p.time
      lock = p.usableLock
      body = p.body
      rate = p.velocity
      velocityError = lock ? p.velocityError : nil
      bound = lock ? p.positionBound(age: 0) : nil
    }
  }
  struct Observation: Encodable {
    let positionWarning = PositionNotice.warning
    let n: Int
    let region: Bool
    let time, now: Double
    let capture, velocity, truth, current: P
    let raw: Reading
    let fix: Reading?
    let link: LinkBudget
    let telemetry: Telemetry
    let breeze: P
  }
  func measure(
    _ site: Site, directory: String, python: String, script: String,
    tracker: isolated DroneTracker = DroneTracker()
  ) throws {
    let codec = try Codec(directory, python, script)
    var optics = try VirtualCamera(seed: world.seed, without: "")
    var seed = world.seed
    let scan = site.spin().padSpin
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    let encoder = JSONEncoder()
    encoder.outputFormatting = .sortedKeys
    var clock = ScriptClock(world)
    let history = (0...340).map { clock.at($0, truth: source) }
    var raw = [Reading]()
    var pictures = [CameraFrame?]()
    var links = [LinkBudget]()
    for n in 0..<150 {
      let t = Double(n) * 0.1
      let p = position(t)
      if t >= 3 && world.clearance(at: p, halfExtents: SimulatedWorld.profile.halfExtents) <= 0 {
        throw DroneFailure.refused("Metre path contact")
      }
      let image = world.render(camera: SimulatedWorld.pose(at: p, yaw: 0), time: t + 0.25)
      let (frame, _) = try optics.expose(image, outdoor: !door)
      let info = history[n * 2]
      raw.append(Reading(tracker.track(frame, telemetry: info)))
      _ = tracker.takeDepth()
      let (bytes, decoded) = try codec.roundtrip(frame)
      let link = LinkBudget(bytes: bytes, seed: &seed)
      pictures.append(link.lost == 0 ? decoded : nil)
      links.append(link)
    }
    try codec.finish()
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    for n in 0..<150 {
      let t = Double(n) * 0.1
      let link = links[n]
      let now = t + Double((link.complete + 49) / 50) * 0.05
      var fix: Reading?
      if var frame = pictures[n] {
        frame.time = t + 0.25 + Double(link.received) / 1000
        fix = Reading(tracker.track(frame, telemetry: history[n * 2 + min(link.received / 50, 2)]))
        _ = tracker.takeDepth()
      }
      let row = Observation(
        n: n, region: door ? position(t).z < world.doorway!.z - 0.12 : t >= 4,
        time: t + 0.25, now: now + 0.25, capture: position(t), velocity: rate(t),
        truth: position(now),
        current: rate(now), raw: raw[n], fix: fix, link: link,
        telemetry: history[Int((now * 20).rounded())],
        breeze: world.wind)
      var data = try encoder.encode(row)
      data.append(10)
      try FileHandle.standardOutput.write(contentsOf: data)
    }
  }
}
