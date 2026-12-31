import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneTrack

private let arm = 0.09

private func residentKB() -> Int {
  #if os(Linux)
    if let line = try? String(contentsOfFile: "/proc/self/status", encoding: .utf8)
      .split(separator: "\n").first(where: { $0.hasPrefix("VmRSS:") }),
      let value = Int(line.split(whereSeparator: { $0.isWhitespace })[1])
    {
      return value
    }
  #endif
  return 0
}

func cpuTime() -> Double {
  #if os(Linux)
    var t = timespec()
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t)
    return Double(t.tv_sec) * 1000 + Double(t.tv_nsec) / 1e6
  #else
    return .nan
  #endif
}

private struct Sensor {
  var rng: UInt32 = 717
  var frozen: [UInt8]?
  var people = 0
  mutating func picture(_ s: Sample, elapsed: Double) -> CameraFrame {
    let v = s.video
    var world = v.world
    // People crossing the centre, visible in the video only. Exclude
    // crossings near the aircraft and verify the inflated box is clear.
    let foot = XYZ(1.15 * sin(elapsed * 0.95), 0, -1.12)
    if elapsed.truncatingRemainder(dividingBy: 28) < 6,
      hypot(foot.x - v.body.position.x, foot.z - v.body.position.z) > 0.9
    {
      world.movePerson(to: foot)
      precondition(
        world.clearance(at: v.body.position, halfExtents: SimulatedWorld.profile.halfExtents) > 0)
      people += 1
    }
    var camera = v.camera
    let q = camera.rotation
    camera.position -=
      XYZ(2 * (q.x * q.z + q.y * q.w), 2 * (q.y * q.z - q.x * q.w), 1 - 2 * (q.x * q.x + q.y * q.y))
      * arm
    var frame = world.render(camera: camera, time: s.time, rgb: false).picture
    frame.lens.fx *= 1.004
    frame.lens.fy *= 1.004
    if (3.1..<3.9).contains(elapsed), let frozen {
      frame.luma = frozen
      return frame
    }
    let gain = Int((0.9 + 0.16 * sin(elapsed * 0.65)) * 256)
    let phase = Int(elapsed * 10)
    var pixels = frame.luma
    for i in pixels.indices {
      rng = rng &* 1_664_525 &+ 1_013_904_223
      let block = ((i % 480) / 8 + (i / 480) / 8 + phase) % 3 - 1
      pixels[i] = UInt8(
        clamping: ((Int(pixels[i]) * gain / 256 + Int(rng >> 29) - 4 + 2 * block) / 4) * 4)
    }
    frame.luma = pixels
    if elapsed < 3.1 { frozen = pixels }
    return frame
  }

}

func runHome(_ id: Int, _ path: String, _ limit: Int, seed: UInt64? = nil) async throws {
  let world = SimulatedWorld(home: id, seed: seed ?? UInt64(101 + id))
  let scan = world.spinScan(rgb: false)
  let profile = SimulatedWorld.profile
  let tracker = DroneTracker(cameraOffset: .init(0, 0, -arm))
  let base = path + "/" + (seed.map { "seed-\($0)-\(id)" } ?? "route-\(id)")
  var plan = "xmin,zmin,xmax,zmax,low,high,finish\n"
  for b in world.boxes {
    plan += "\(b.low.x),\(b.low.z),\(b.high.x),\(b.high.z),\(b.low.y),\(b.high.y),\(b.finish)\n"
  }
  try plan.write(toFile: base + "-floor.csv", atomically: true, encoding: .utf8)
  let file = base + ".csv"
  try
    "flight,t,x,y,z,px,py,pz,confidence,error,ms,rss,returning,speed,state,delay,depth,usable,far,textured,keys,points,loops,rays,metric,anchor,path,sigma,gain,bx,bz,cpuMS\n"
    .write(
      toFile: file, atomically: true, encoding: .utf8)
  let handle = try FileHandle(forWritingTo: URL(fileURLWithPath: file))
  defer { try? handle.close() }
  try handle.seekToEnd()
  try await tracker.begin(scan: scan, profile: profile)
  var audit = BridgeAudit()
  var speeds = SpeedAudit()
  var offset = 0.0
  var sensor = Sensor()
  if let seed { sensor.rng = UInt32(truncatingIfNeeded: seed) }
  // Home 6 is also the endurance case. Keep the same tracker over three
  // batteries. No call to begin() at the intervening landings.
  for flight in 0..<(id == 6 && limit == .max ? 3 : 1) {
    let frames = try sortie(world, seconds: id == 6 ? 300 : 240, offset: offset)
    var readings = AircraftReadings(world: world, mode: .realistic)
    for row in frames.prefix(limit) {
      // The archived input is the historical physical sample.
      var source = row.telemetry
      source.attitude = source.attitude.map { $0 + XYZ(0.01, 0.43 + 0.0008 * row.time, 0) }
      source.gimbalPitch = source.gimbalPitch.map { $0 + 0.009 }
      readings.enqueue(source)
    }
    var errors = [Double]()
    var worst = 0.0
    var confident = 0
    if let door = world.doorway, id != 3 {
      #expect(frames.contains { $0.video.body.position.z < door.z - 1.5 })
    }
    var seenLock = false
    var lost = false
    var regained = false
    var rss = residentKB()
    var lastError = Double.infinity
    var rows = ""
    for (i, s) in frames.prefix(limit).enumerated() {
      let elapsed = s.time - frames[0].time
      if seed != nil {
        try #require(
          world.clearance(
            at: s.video.body.position,
            halfExtents: profile.halfExtents) > 0, "Contact at frame \(i)")
      }
      let picture = sensor.picture(s, elapsed: elapsed)
      let telemetry = readings.receive(at: s.time)
      let textured = hasTexture(picture)
      let far = id != 3 && s.video.body.position.z < (world.doorway?.z ?? -.infinity) - 0.12
      let cpu = cpuTime()
      let start = DispatchTime.now().uptimeNanoseconds
      let result = await tracker.track(picture, telemetry: telemetry)
      let depth = await tracker.takeDepth()
      let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
      let cpuMS = cpuTime() - cpu
      let stats = await tracker.mapStats!
      if i % 50 == 0 { rss = residentKB() }
      let p = s.video.body.position
      let q = result.body?.position ?? XYZ(repeating: .nan)
      let e = distance(p - q)
      if seed != nil {
        speeds.record(
          i, result, stats.anchored != 0, s.video.velocity, e, s.time - result.time, far: far)
      }
      if seed != nil { audit.observe(i, picture, telemetry, result, p, depth) }
      if e.isFinite { errors.append(e) }
      if result.usableLock {
        #expect(
          e <= result.positionBound(age: s.time - result.time),
          "Home \(id) seed \(String(describing: seed)) flight \(flight) frame \(i)")
        worst = max(worst, e)
        confident += 1
      }
      if elapsed < 3.1 && result.usableLock { seenLock = true }
      if seenLock && elapsed >= 3.1 && elapsed <= 3.6 && result.state == .lost { lost = true }
      if (3.6..<3.9).contains(elapsed) { #expect(result.state == .lost && result.body == nil) }
      if lost && elapsed >= 3.9 && result.usableLock { regained = true }
      lastError = e
      rows +=
        "\(flight),\(s.time),\(p.x),\(p.y),\(p.z),\(q.x),\(q.y),\(q.z),\(result.confidence),\(result.error),\(ms),\(rss),\(s.returning ? 1:0),\(distance(s.video.velocity)),\(result.state.rawValue),\(s.time-offset-s.video.time),\(depth == nil ? 0:1),\(result.usableLock ? 1:0),\(far ? 1:0),\(textured ? 1:0),\(stats.keyframes),\(stats.landmarks),\(stats.loops),\(stats.bearings),\(stats.metric),\(stats.anchored),\(stats.path),\(stats.sigma),\(stats.speedScale),\(stats.bias.x),\(stats.bias.z),\(cpuMS)\n"
      if i % 50 == 49 || i + 1 == min(limit, frames.count) {
        try handle.write(contentsOf: Data(rows.utf8))
        rows = ""
      }
    }
    let log = FlightLog()
    print(
      "home", id, flight, frames.count, "poses", errors.count, "confident", confident, "worst",
      worst, "return", lastError, "people", sensor.people, "median/p95",
      log.percentile(errors, 0.5), log.percentile(errors, 0.95))
    if seed != nil {
      #expect(confident > 0 && lost && regained)
    }
    if limit == .max {
      #expect(lost && regained)
      #expect(log.percentile(errors, 0.5) < 0.05)
      #expect(log.percentile(errors, 0.95) < 0.12)
      #expect(worst <= 0.20)
      #expect(lastError < 0.12)
    }
    offset = frames.last!.time + 10
  }
  try audit.write(base)
  if seed != nil { try speeds.write(base) }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["LONG_OUT"] != nil))
func longFlights() async throws {
  let env = ProcessInfo.processInfo.environment
  let ids = (env["HOMES"] ?? "01234567").compactMap { $0.wholeNumberValue }
  for id in ids {
    do { try await runHome(id, env["LONG_OUT"]!, Int(env["LIMIT"] ?? "") ?? .max) } catch {
      Issue.record("Home \(id) failed: \(error)")
    }
  }
}
