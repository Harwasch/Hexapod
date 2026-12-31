import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

// CaptureSites records collision-checked flights of the original simulated
// pilot. Only this renderer and scorer see truth. The estimator receives the
// decoded luma, pressure height, body speed, heading, gimbal and GPS fixes.
private struct SiteSample {
  let time, exposure: Double
  let body, camera: Pose
  let speed, gps: XYZ
  let gpsError: Double
  let telemetry: Telemetry
  let glare, jump: Bool
}

private func samples(_ key: String) throws -> [SiteSample] {
  let dir =
    ProcessInfo.processInfo.environment["TRACK_PATHS"] ?? FileManager.default
    .homeDirectoryForCurrentUser.path + "/.cache/drone-scan/out/c/replay/path"
  let bytes = try Data(contentsOf: URL(fileURLWithPath: dir + "/" + key + ".f64"))
  guard bytes.count.isMultiple(of: 31 * 8), (248...2_480_000).contains(bytes.count) else {
    throw DroneFailure.refused("Truncated capture")
  }
  let data = bytes.withUnsafeBytes { b in
    stride(from: 0, to: b.count, by: 8).map { b.loadUnaligned(fromByteOffset: $0, as: Double.self) }
  }
  guard data.allSatisfy({ abs($0) < 10000 }) else { throw DroneFailure.refused("Invalid capture") }
  return stride(from: 0, to: data.count, by: 31).map { i in
    func v(_ j: Int) -> XYZ { XYZ(data[i + j], data[i + j + 1], data[i + j + 2]) }
    func pose(_ j: Int) -> Pose { Pose(position: v(6), rotation: SIMD4(v(j), data[i + j + 3])) }
    let t = Telemetry(
      receivedAt: data[i + 2], flight: .flying, height: data[i + 3],
      velocity: v(12), attitude: v(15), gimbalPitch: data[i + 4], sourceOrder: UInt64(i / 31 + 1))
    return SiteSample(
      time: data[i], exposure: data[i + 1], body: pose(21), camera: pose(25),
      speed: v(9), gps: v(18), gpsError: data[i + 5], telemetry: t, glare: data[i + 29] > 0,
      jump: data[i + 30] > 0)
  }
}

// Offline upper bound with exact geometry, never a proof for the aircraft.
// Distance to a fixed obstacle is 1-Lipschitz. Subtract half a sample
// spacing to cover the continuous swept path between samples.
private func clearance(_ world: SimulatedWorld, _ pose: PoseEstimate, at time: Double) -> (
  Double, Double
) {
  guard pose.usableLock, let p = pose.body?.position else { return (0, 0) }
  let v = pose.velocity ?? .zero
  let speed = distance(v)
  let length = 0.5
  let d = speed > 0.01 ? v * (length / speed) : .zero
  let hull = distance(SimulatedWorld.profile.halfExtents) + 0.08
  var gap = Double.infinity
  for i in 0...10 {
    let q = p + d * (Double(i) / 10)
    let free = min(world.space.ceiling - q.y, world.clearance(at: q, halfExtents: .zero))
    gap = min(gap, free)
  }
  gap = max(0, gap - hull - length / 20)
  let limit = pose.motionLimit(
    age: time - pose.time, clearance: gap, travel: length,
    braking: SimulatedWorld.profile.fullStick!.braking!, cap: 0.5, wind: 0.36)
  return (gap, limit)
}

private func illuminate(_ view: inout CameraFrame, _ time: Double) {
  // A soft moving shadow edge, exposure changes and read noise on
  // top of the renderer's sun washout.
  var y = view.luma
  var rng = UInt32(time * 1000)
  let edge = Int(240 + 320 * sin(time * 0.7))
  let gain = Int(235 + 51 * cos(time * 0.47))
  for i in y.indices {
    rng = rng &* 1_664_525 &+ 1_013_904_223
    let light = min(256, max(150, 206 + (i % 480) - edge + (i / 480) / 4))
    y[i] = UInt8(clamping: (Int(y[i]) * light * gain / 65536) + Int(rng >> 29) - 4)
  }
  view.luma = y
}

func outdoorRun(_ site: SimulatedWorld.Site, _ out: String, high: Bool, seed: UInt64? = nil)
  async throws
{
  let world = SimulatedWorld(site: site, seed: seed ?? 313)
  let key = "\(high ? "high" : "site")-\(site.rawValue)"
  let recorded = try samples(key)
  let states = seed == nil ? recorded : Array(recorded.prefix(700))
  let name = seed.map { "seed-\($0)-\(site.rawValue)" } ?? key
  let anchor = try #require(
    GPSMeasurement(
      time: 0, latitude: 43, longitude: -115, altitude: 500,
      horizontalError: 0.1, verticalError: 0.2))
  let tie = try #require(
    GlobeTie(origin: anchor, spinOrigin: .zero, heading: 0.36, headingError: 0.003))
  // F's receiver rounds at 0.1 m/s with gain up to 9%, 2.5 cm/s
  // correlated offsets per axis and a pressure wave. These are
  // assumptions for simulation, never a hardware calibration.
  let noise = try #require(
    MotionNoise(
      speed: 0.055, bias: 0.045, scale: 0.09 / sqrt(3), height: 0.08,
      heading: 0.035, yawWalk: 0.001))
  try await score(DroneTracker(globeTie: tie, motionNoise: noise), world, name, out, tie, states)
}

private func score(
  _ tracker: isolated DroneTracker, _ world: SimulatedWorld, _ key: String,
  _ out: String, _ tie: GlobeTie, _ states: [SiteSample]
) throws {
  try tracker.begin(scan: world.spinScan(rgb: false), profile: SimulatedWorld.profile)
  var csv =
    "flight,t,x,y,z,px,py,pz,confidence,error,ms,rss,returning,speed,state,delay,depth,usable,far,textured,glare,jump,sky,keys,points,loops,rays,metric,anchor,path,sigma,gain,bx,bz,cue,bound,clearance,limit,age,field,distant,velocityError,stamp,cpuMS,stereoPoints,stereoInliers\n"
  var audit = BridgeAudit()
  var speeds = SpeedAudit()
  var worst = 0.0
  var falseSky = 0
  var maps = 0
  var locked = 0
  var counts: [String: Int] = [:]
  var glare = 0
  var depthErrors = [Double]()
  var depthClaims = [Double]()
  var readings = AircraftReadings(world: world, mode: .realistic)
  for s in states {
    var source = s.telemetry
    source.receivedAt -= 0.04
    readings.enqueue(source)
  }
  for (i, s) in states.enumerated() {
    let telemetry = readings.receive(at: s.time)
    if key.hasPrefix("seed-") {
      try #require(
        world.clearance(at: s.body.position, halfExtents: SimulatedWorld.profile.halfExtents) > 0)
    }
    if s.glare { glare += 1 }
    var view = world.render(camera: s.camera, time: s.exposure, rgb: false)
    view.picture.time = s.time
    illuminate(&view.picture, s.time)
    if i % 5 == 0, let fix = tie.globe(position: s.gps, time: s.time, error: s.gpsError) {
      tracker.observeGPS(fix)
    }
    let cpu = cpuTime()
    let start = DispatchTime.now().uptimeNanoseconds
    let pose = tracker.track(view.picture, telemetry: telemetry)
    let depth = tracker.takeDepth()
    let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
    let cpuMS = cpuTime() - cpu
    let p = s.body.position
    let q = pose.body?.position ?? XYZ(repeating: .nan)
    let e = distance(p - q)
    if key.hasPrefix("seed-") { audit.observe(i, view.picture, telemetry, pose, p, depth) }
    let age = s.time - pose.time
    let bound = pose.positionBound(age: age)
    if key.hasPrefix("seed-") {
      speeds.record(i, pose, tracker.mapStats?.anchored != 0, s.speed, e, age)
    }
    let (gap, limit) = clearance(world, pose, at: s.time)
    if pose.usableLock {
      #expect((pose.source == .camera) == (tracker.evidence == .camera))
      #expect(pose.source != .gps || (pose.camera == nil && bound.isFinite))
      counts[tracker.evidence.rawValue, default: 0] += 1
      if pose.source == .camera && tracker.stereoInliers > 0 {
        #expect(tracker.stereoInliers >= 24 && pose.camera != nil && bound >= 1.5)
        counts["stereo", default: 0] += 1
      }
      #expect(e <= bound, "\(key) frame \(i)")
      worst = max(worst, e)
      locked += 1
    }
    var sky = 0
    if let depth {
      #expect(depth.positionBound == bound && bound.isFinite)
      maps += 1
      #expect((0...1).contains(depth.texture ?? .nan))
      for (j, d) in depth.metres.enumerated() where d > 0 {
        let x = (2 * (j % depth.width) + 1) * 480 / (2 * depth.width)
        let y = (2 * (j / depth.width) + 1) * 270 / (2 * depth.height)
        let z = view.depth.metres[y * 480 + x]
        if z == 0 {
          sky += 1
          if sky == 1 { print(key, "sky at frame", i, "pixel", x, y, "depth", d) }
        } else {
          depthErrors.append(Double(abs(z - d) / z))
          depthClaims.append(depth.relativeError)
        }
      }
    }
    falseSky += sky
    let stats = tracker.mapStats!
    csv +=
      "0,\(s.time),\(p.x),\(p.y),\(p.z),\(q.x),\(q.y),\(q.z),\(pose.confidence),\(pose.error),\(ms),0,0,\(distance(s.speed)),\(pose.state.rawValue),\(s.time-s.exposure),\(depth == nil ? 0:1),\(pose.usableLock ? 1:0),\(distance(p)>5 ? 1:0),\(hasTexture(view.picture) ? 1:0),\(s.glare ? 1:0),\(s.jump ? 1:0),\(sky),\(stats.keyframes),\(stats.landmarks),\(stats.loops),\(stats.bearings),\(stats.metric),\(stats.anchored),\(stats.path),\(stats.sigma),\(stats.speedScale),\(stats.bias.x),\(stats.bias.z),\(tracker.evidence.rawValue),\(bound),\(gap),\(limit),\(age),\(tracker.fieldBearings),\(tracker.distantBearings),\(pose.velocityError),\(depth?.positionBound ?? -1),\(cpuMS),\(tracker.stereoPoints),\(tracker.stereoInliers)\n"
  }
  try csv.write(toFile: out + "/\(key).csv", atomically: true, encoding: .utf8)
  let log = FlightLog()
  print(
    "site", key, states.count, "lock", locked, "worst", worst, "maps", maps, "sky", falseSky,
    "depth", depthErrors.count, log.percentile(depthErrors, 0.5), log.percentile(depthClaims, 0.5))
  print(
    key, "camera", counts["camera", default: 0], "of", states.count, "coast",
    counts["coast", default: 0], "gps", counts["gps", default: 0])
  print(key, "of which stereo", counts["stereo", default: 0])
  #expect(
    counts["camera", default: 0] + counts["gps", default: 0] + counts["coast", default: 0] == locked
  )
  #expect(counts["camera", default: 0] > 0)
  #expect(locked > 0 && maps > 0)
  #expect(worst <= 0.2)
  #expect(log.percentile(depthErrors, 0.5) < log.percentile(depthClaims, 0.5))
  #expect(falseSky == 0)
  if world.home != SimulatedWorld.Site.factory.rawValue { #expect(glare > 0) }
  try audit.write(out + "/" + key)
  if key.hasPrefix("seed-") { try speeds.write(out + "/" + key) }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["OUTDOOR_OUT"] != nil))
func outdoor() async {
  let out = ProcessInfo.processInfo.environment["OUTDOOR_OUT"]!
  for high in [true, false] {
    for site in SimulatedWorld.Site.allCases {
      if high && site != .property && site != .factory { continue }
      do { try await outdoorRun(site, out, high: high) } catch {
        Issue.record("Outdoor \(site) high=\(high) failed \(error)")
      }
    }
  }
}
