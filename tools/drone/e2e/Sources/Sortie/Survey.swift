import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

/// Kinematic camera fixture. No wishes, commands, or feedback from the estimator.
/// Times are relative to the first exposure. Positions use metres, +Y up.
struct SurveyRoute {
  let world: SimulatedWorld
  let corners: [SIMD2<Double>]
  let shape: String

  var ascentEnd: Double { shape == "straight" ? 12 : 8 }
  var descentStart: Double { shape == "straight" ? 158 : 696 }
  var duration: Int { shape == "straight" ? 170 : 720 }

  init(_ world: SimulatedWorld) {
    self.world = world
    let seed = world.seed
    let width = 36 + Double(seed % 7)
    let depth = 37 + Double((seed / 3) % 5)
    let launch = SIMD2(world.launch.position.x, world.launch.position.z)
    if world.home == 9 && launch == SIMD2(0, 50) {
      shape = "straight"
      corners = [launch, launch - SIMD2(0, 100)]
      return
    }
    let west = launch - SIMD2(width, 0)
    let far = launch - SIMD2(0, depth)
    switch seed % 3 {
    case 0:
      shape = "perimeter"
      corners = [launch, west, west - SIMD2(0, depth), far]
    case 1:
      shape = "crossed"
      corners = [launch, west, far, west - SIMD2(0, depth)]
    default:
      shape = "offset"
      corners = [launch, west, west + SIMD2(8, -depth), far + SIMD2(8, 0)]
    }
  }

  struct Point {
    let position: P
    let yaw, pitch: Double
    let leg: Int
    var body: Pose { SimulatedWorld.pose(at: position, yaw: yaw) }
    var camera: Pose { SimulatedWorld.pose(at: position, yaw: yaw, pitch: pitch) }
  }

  func point(_ t: Double) -> Point {
    func ramp(_ t: Double, _ duration: Double) -> Double {
      let u = max(0, min(1, t / duration))
      return u * u * (3 - 2 * u)
    }
    if shape == "straight" {
      let h = ramp(t - 1, 11) * (1 - ramp(t - 158, 11))
      let travel = ramp(t - 12, 70) - ramp(t - 88, 70)
      // The controller rejects residual wind at each end of the measured leg.
      let gust = 0.012 * sin(t * 0.7 + Double(world.seed % 997))
      let residual = world.wind * (gust * sin(.pi * travel))
      let delta = P(0, (5 - world.launch.position.y) * h, -100 * travel)
      return Point(
        position: world.launch.position + delta + residual,
        yaw: .pi * ramp(t - 82, 6), pitch: -0.96 * h, leg: t < 85 ? 0 : 1)
    }
    let segment = min(15, max(0, Int(floor((t - 8) / 43))))
    let u = t - 8 - 43 * Double(segment)
    let a = corners[segment % 4]
    let b = corners[(segment + 1) % 4]
    let last = corners[(segment + 3) % 4]
    let yaw0 = segment == 0 ? 0 : atan2(a.x - last.x, last.y - a.y)
    let turn = atan2(b.x - a.x, a.y - b.y) - yaw0
    let yaw = yaw0 + atan2(sin(turn), cos(turn)) * ramp(u, 6)
    let s = ramp(u - 6, 37)
    let xz = a + (b - a) * s
    let levels = [6.5, 4.5, 10.0, 8.0]
    let start = segment == 0 ? 2.0 : levels[segment % 4]
    let height = start + (levels[(segment + 1) % 4] - start) * s
    let h0 = SimulatedWorld.profile.halfExtents.y
    let up = ramp(t - 1, 7)
    let down = ramp(t - 696, 23)
    let airborne = up * (1 - down)
    let pitch = (-0.12 - 0.73 * ramp(u - 6, 12) * (1 - ramp(u - 32, 10))) * airborne
    let base = P(xz.x, world.groundHeight(x: xz.x) + h0 + (height - h0) * airborne, xz.y)
    // Integral of the simulator's residual wind and oscillation velocities.
    // The position controller removes the accumulated offset at touchdown.
    let phase = Double(world.seed % 997)
    let drift =
      world.wind * (0.012 / 0.7 * (cos(phase) - cos(phase + 0.7 * t)))
      + P(0.006 * (1 - cos(t)), 0.019 / 2.7 * sin(2.7 * t), 0.007 / 0.6 * (1 - cos(0.6 * t)))
    return Point(position: base + drift * airborne, yaw: yaw, pitch: pitch, leg: segment)
  }

  func sample(_ i: Int, readings: inout ScriptClock) -> PathSample {
    let t = Double(i) / 10
    let p = point(t)
    let info = readings.at(i * 2) { t in
      let m = point(t)
      let v = (m.position - point(t - 0.05).position) / 0.05
      let speed = P(v.x * cos(m.yaw) + v.z * sin(m.yaw), v.y, -v.x * sin(m.yaw) + v.z * cos(m.yaw))
      let phase: Telemetry.Flight =
        t < 1 || t >= Double(duration - 1)
        ? .grounded : t < ascentEnd ? .takingOff : t < descentStart ? .flying : .landing
      return Telemetry(
        receivedAt: t + 0.25, flight: phase, motorsOn: phase != .grounded,
        batteryPercent: 100 - max(0, t) / 7.2, batteryCritical: t >= 648,
        height: m.position.y - world.launch.position.y,
        velocity: speed, attitude: [0, atan2(sin(m.yaw), cos(m.yaw)), 0], gimbalPitch: m.pitch,
        landingDemanded: t >= 648)
    }
    return PathSample(
      n: i, time: t + 0.25, body: p.body, camera: p.camera, rawTelemetry: info, telemetry: info)
  }
}

private struct SurveyFrame: Encodable {
  let positionWarning = PositionNotice.warning
  let n, leg: Int
  let time: Double
  let body, camera: Pose
  let telemetry: Telemetry?
  let satellite: Telemetry.Satellite?
  let source: PoseEstimate.Source?
  let gpsResidual: P?
  let link: LinkBudget
  let delivered: Bool
  let estimate: Pose?
  let bound: Double?
  let sensor: SensorReading
  let clearance: Double
  let ground: P?
  let anchored, cameraLock: Bool
  let loops: Int?

  // Scoring only. Reconstruct the actual centre pixel, distinguishing
  // ground from nearer occluders in the rendered view.
  static func patch(_ view: DepthView, _ world: SimulatedWorld) -> P? {
    let x = view.width / 2
    let y = view.height / 2
    let u = ((Double(x) + 0.5) / Double(view.width) - view.lens.cx) / view.lens.fx
    let v = ((Double(y) + 0.5) / Double(view.height) - view.lens.cy) / view.lens.fy
    let depth = Double(view.metres[y * view.width + x])
    let hit = view.camera.position + view.camera.rotate(P(u, -v, -1)) * depth
    return depth > 0 && abs(hit.y - world.groundHeight(x: hit.x)) < 0.01 ? hit : nil
  }
}

private struct SurveyResult: Encodable {
  let positionWarning = PositionNotice.warning
  let assumptions = Trial.record
  let tracker = "DroneTracker"
  let readings = AircraftReadings.Mode.selected.rawValue
  let seed: UInt64
  let shape: String
  let seconds: Int
  let wind: P
  let landingError: Double
  let replay: Bool
  let cue: String
}

func survey(_ stage: Stage, directory: String, python: String, script: String) async throws {
  let visit = try SurveyVisit(stage)
  try await flySurvey(
    visit, directory: directory, python: python, script: script, tracker: visit.tracker)
}

// The receiver and the place stay off the async frame, as in LossFlight.
private final class SurveyVisit: Sendable {
  let site: Site
  let cue: String
  let receiver: SatelliteReceiver
  let tracker: DroneTracker
  @inline(never)
  init(_ stage: Stage) throws {
    let site = stage.site
    let cue = ProcessInfo.processInfo.environment["SORTIE_CUE"] ?? "none"
    guard ["none", "camera", "gps"].contains(cue) else {
      throw DroneFailure.refused("Unknown survey cue")
    }
    let receiver = try SatelliteReceiver(site.world)
    // Both paired arms have identical calibration. Only one receives fixes.
    tracker =
      cue == "none"
      ? DroneTracker()
      : DroneTracker(globeTie: receiver.tie, motionNoise: receiver.noise)
    (self.site, self.cue, self.receiver) = (site, cue, receiver)
  }
}

private func flySurvey(
  _ visit: SurveyVisit, directory: String, python: String, script: String,
  tracker: isolated DroneTracker
) throws {
  let site = visit.site
  let cue = visit.cue
  let env = ProcessInfo.processInfo.environment
  let route = SurveyRoute(site.world)
  guard let seconds = Int(env["SORTIE_SECONDS"] ?? String(route.duration)),
    (1...route.duration).contains(seconds),
    site.world.home == 9
  else { throw DroneFailure.refused("Survey duration or world") }
  let replay: [PathSample]?
  if let path = env["SORTIE_REPLAY"] {
    let text = try String(contentsOfFile: path, encoding: .utf8)
    replay = try text.split(separator: "\n").prefix(seconds * 10).map {
      try JSONDecoder().decode(PathSample.self, from: Data($0.utf8))
    }
    guard replay?.count == seconds * 10 else { throw DroneFailure.refused("Short replay") }
  } else {
    replay = nil
  }
  var readings = ScriptClock(site.world)
  var receiver = visit.receiver
  var optics = try VirtualCamera(seed: site.world.seed)
  var seed = site.world.seed
  try tracker.begin(scan: site.spin().padSpin, profile: SimulatedWorld.profile)
  let codec = try Codec("-", python, script)
  let path = directory + "/ticks.jsonl"
  guard FileManager.default.createFile(atPath: path, contents: nil) else {
    throw DroneFailure.unsupported
  }
  let file = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
  let encoder = JSONEncoder()
  encoder.outputFormatting = .sortedKeys
  var last = site.world.launch.position
  for i in 0..<(seconds * 10) {
    let sample = replay?[i] ?? route.sample(i, readings: &readings)
    let time = Double(i) / 10
    guard sample.validMode, sample.n == i, abs(sample.time - time - 0.25) < 1e-6 else {
      throw DroneFailure.refused("Reordered survey")
    }
    let p = sample.body.position
    if replay == nil && time >= route.ascentEnd && time < route.descentStart {
      guard site.world.clearance(at: p, halfExtents: SimulatedWorld.profile.halfExtents) > 0,
        !site.world.boxes.dropFirst().contains(where: {
          $0.intersects(from: last, to: p, halfExtents: SimulatedWorld.profile.halfExtents)
        })
      else { throw DroneFailure.refused("Survey collision at picture \(i)") }
    }
    let frame = site.world.render(camera: sample.camera, time: sample.time)
    let (picture, sensor) = try optics.expose(frame, outdoor: true)
    let (bytes, decoded) = try codec.roundtrip(picture)
    let link = LinkBudget(bytes: bytes, seed: &seed)
    let packet =
      cue == "gps" && i.isMultiple(of: 2)
      ? try receiver.sample(at: p, time: sample.time, world: site.world) : nil
    let fix = sample.telemetry?.satelliteFix(packet)
    if let fix { tracker.observeGPS(fix) }
    var pose: PoseEstimate?
    // G's trace fixes the actual delivery mask and timestamp. Never use its pose.
    let receipt =
      replay == nil
      ? (link.lost == 0 ? sample.time + Double(link.received) / 1000 : nil)
      : try sample.receiptTime()
    if let receipt {
      guard receipt >= sample.time, var f = decoded else {
        throw DroneFailure.refused("Missing or reordered decoded picture")
      }
      f.time = receipt
      pose = tracker.track(f, telemetry: sample.telemetry)
      _ = tracker.takeDepth()
    }
    let lock = pose?.usableLock == true
    let stats = tracker.mapStats
    let row = SurveyFrame(
      n: i, leg: route.point(time).leg, time: sample.time, body: sample.body, camera: sample.camera,
      telemetry: sample.telemetry, satellite: packet, source: lock ? pose?.source : nil,
      gpsResidual: packet?.measurement.flatMap(receiver.tie.locate).map { $0.position - p },
      link: sample.link ?? link, delivered: pose != nil,
      estimate: lock ? pose?.body : nil,
      bound: lock ? pose?.positionBound(age: 0) : nil, sensor: sensor,
      clearance: site.world.clearance(at: p, halfExtents: .zero),
      ground: SurveyFrame.patch(frame.depth, site.world),
      anchored: lock && (stats?.anchored ?? 0) != 0,
      cameraLock: pose?.camera != nil, loops: stats.map { Int($0.loops) })
    var data = try encoder.encode(row)
    data.append(10)
    try file.write(contentsOf: data)
    last = p
  }
  try file.close()
  try codec.finish()
  let outcome = SurveyResult(
    seed: site.world.seed, shape: route.shape, seconds: seconds,
    wind: site.world.wind, landingError: (last - site.world.launch.position).norm,
    replay: replay != nil, cue: cue)
  try encoder.encode(outcome).write(
    to: URL(fileURLWithPath: directory + "/outcome.json"), options: .atomic)
}
