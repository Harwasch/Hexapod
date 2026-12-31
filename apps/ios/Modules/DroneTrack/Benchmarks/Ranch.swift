import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Simulated recording. The scorer exports the known poses separately
// for an offline, oracle-centred correspondence audit. They are never
// used as tracker inputs. Cached pixels preserve identical codec damage.
private struct RanchExposure: Codable {
  let pose: Pose
  let received: Double
  let packet: Telemetry
  let delivered: Bool
  let height: Double
}

extension Doorways {
  static func ranch(
    _ tracker: isolated DroneTracker, _ mode: String, _ cache: String, _ dir: String
  ) throws {
    let world = try SimulatedWorld(site: .property, seed: 1).launching(at: [20, 32.5])
    var scan = ninthSpin(world)
    scan.keyframes.removeAll { $0.depth.positionBound == 0.06 }
    try tracker.begin(scan: scan, profile: SimulatedWorld.profile)
    let fm = FileManager.default
    try fm.createDirectory(atPath: cache, withIntermediateDirectories: true)
    try fm.createDirectory(atPath: dir, withIntermediateDirectories: true)
    let stem = cache + "/" + mode
    let meta = URL(fileURLWithPath: stem + ".json")
    let luma = URL(fileURLWithPath: stem + ".y")
    var samples = [RanchExposure]()
    var pixels = Data()
    let k = SimulatedWorld.lens
    if fm.fileExists(atPath: meta.path) {
      samples = try JSONDecoder().decode([RanchExposure].self, from: Data(contentsOf: meta))
      pixels = try Data(contentsOf: luma)
    } else {
      var clock = ScriptClock(world, mode: .realistic)
      var radio = AircraftReadings(world: world, mode: .realistic)
      let survey = mode == "survey" || mode == "down"
      // Keep F's body path and link masks. Pan down towards the
      // launch ground before the yaw instead of following the horizon.
      func inclination(_ t: Double) -> Double {
        let u = min(1, max(0, (t - 2) / 6))
        return -1.04 * u * u * (3 - 2 * u)
      }
      var route = Level(world: world)
      if mode == "low" { route.height = 2.5 }
      if mode == "slow" { route.climb = 16 }
      if mode == "overlap" { route.travel = 54 }
      let codec = try Codec()
      var sensor = try VirtualCamera(seed: 1)
      var random: UInt64 = 1
      var rows = [PathSample]()
      if survey {
        let data = try String(contentsOfFile: cache + "/ranch.jsonl", encoding: .utf8)
        rows = try data.split(separator: "\n").prefix(360).map {
          try JSONDecoder().decode(PathSample.self, from: Data($0.utf8))
        }
        for r in rows {
          var p = r.rawTelemetry
          p.receivedAt -= 0.04
          if mode == "down" { p.gimbalPitch = inclination(r.time - 0.25 - 0.04) }
          radio.enqueue(p)
        }
      }
      var previous = world.launch.position
      let n = survey ? 360 : Int((route.climb + 5 + route.travel * 15 / 36) * 10)
      for i in 0..<n {
        let t = Double(i) * 0.1
        let (p, yaw, pitch) = route.state(t)
        var pose = survey ? rows[i].camera : SimulatedWorld.pose(at: p, yaw: yaw, pitch: pitch)
        if mode == "down" {
          let body = rows[i].body
          pose = SimulatedWorld.pose(
            at: body.position, yaw: -2 * atan2(body.rotation.y, body.rotation.w),
            pitch: inclination(t))
        }
        guard
          world.boxes.dropFirst().allSatisfy({
            !$0.intersects(
              from: previous, to: pose.position, halfExtents: SimulatedWorld.profile.halfExtents)
          })
        else { throw DroneFailure.refused("Blocked prefix") }
        previous = pose.position
        let time = survey ? rows[i].time : t + 0.25
        let view = world.render(camera: pose, time: time)
        let image = try codec.decode(sensor.expose(view, outdoor: true).0)
        let link = (survey ? rows[i].link : nil) ?? LinkBudget(bytes: codec.bytes, seed: &random)
        let receipt = image.time + Double(link.received) / 1000
        let packet = survey ? radio.receive(at: receipt) : clock.at(2 * i, truth: route.source)
        pixels.append(contentsOf: image.luma)
        samples.append(
          .init(
            pose: pose, received: receipt, packet: packet, delivered: link.lost == 0,
            height: pose.position.y - world.groundHeight(x: pose.position.x)))
      }
      try pixels.write(to: luma)
      try JSONEncoder().encode(samples).write(to: meta)
    }
    try exportSpin(scan, cache + "/spin.bin", k)
    let size = 480 * 270
    guard pixels.count == size * samples.count else {
      throw DroneFailure.refused("Truncated recording")
    }
    var csv =
      "i,height,west,delivered,lock,error,radius,metric,bearings,retained,anchor,cells,rms,confidence,ms\n"
    var locks = 0
    var misses = 0
    for (i, r) in samples.enumerated() {
      let frame = CameraFrame(
        time: r.received, width: 480, height: 270,
        luma: Array(pixels[(i * size)..<((i + 1) * size)]), lens: k)
      let start = DispatchTime.now().uptimeNanoseconds
      let value = r.delivered ? tracker.track(frame, telemetry: r.packet) : nil
      _ = tracker.takeDepth()
      let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
      let a = tracker.mapStats!
      let actual = ((value?.body?.position ?? P(repeating: .nan)) - r.pose.position).norm
      let radius = 3 * (value?.error ?? .infinity)
      if value?.usableLock == true {
        locks += 1
        if !(actual <= radius && radius.isFinite) { misses += 1 }
      }
      csv +=
        "\(i),\(r.height),\(20-r.pose.position.x),\(r.delivered ? 1:0),\(value?.usableLock==true ? 1:0),\(actual),\(radius),"
      csv +=
        "\(a.metric),\(a.bearings),\(a.landmarks),\(a.anchored),\(a.cells),\(a.rms),\(value?.confidence ?? 0),\(ms)\n"
    }
    try csv.write(toFile: dir + "/" + mode + ".csv", atomically: true, encoding: .utf8)
    print("Simulated", mode, locks, samples.count, "miss", misses)
    if misses > 0 { throw DroneFailure.refused("Position beyond radius") }
  }

  static func exportSpin(_ scan: SpinScan, _ path: String, _ k: Lens) throws {
    if !FileManager.default.fileExists(atPath: path) {
      var binary = Data()
      func put(_ values: [Double]) { values.withUnsafeBytes { binary.append(contentsOf: $0) } }
      func pose(_ p: Pose) {
        put([
          p.position.x, p.position.y, p.position.z, p.rotation.x, p.rotation.y, p.rotation.z,
          p.rotation.w,
        ])
      }
      put([k.fx, k.fy, k.cx, k.cy, Double(scan.keyframes.count)])
      for key in scan.keyframes {
        pose(key.depth.camera)
        put([key.picture.time, key.depth.positionBound ?? 1])
        binary.append(contentsOf: key.picture.luma)
        key.depth.metres.withUnsafeBytes { binary.append(contentsOf: $0) }
      }
      try binary.write(to: URL(fileURLWithPath: path))
    }
  }
}
