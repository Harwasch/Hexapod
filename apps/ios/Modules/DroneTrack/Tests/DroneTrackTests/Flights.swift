import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

func distance(_ v: SIMD3<Double>) -> Double { (v * v).sum().squareRoot() }

struct FlightLog {
  var errors = [Double](), claimed = [Double](), ms = [Double](), depths = [Double]()
  var depthClaims = [Double]()
  var warningPictures = 0
  var confident = 0, worst = 0.0, worstFrame = 0, maps = 0
  var csv = "i,x,y,z,px,py,pz,confidence,error,ms\n"
  mutating func run(
    _ tracker: DroneTracker, _ view: SpinScan.Keyframe, _ telemetry: Telemetry? = nil
  ) async {
    let t = DispatchTime.now().uptimeNanoseconds
    let result = await tracker.track(view.picture, telemetry: telemetry)
    let map = await tracker.takeDepth()
    ms.append(Double(DispatchTime.now().uptimeNanoseconds - t) / 1e6)
    let p = view.depth.camera.position
    let q = result.camera?.position ?? SIMD3<Double>(repeating: .nan)
    csv +=
      "\(ms.count),\(p.x),\(p.y),\(p.z),\(q.x),\(q.y),\(q.z),\(result.confidence),\(result.error),\(ms.last!)\n"
    guard result.camera != nil else { return }
    let e = distance(p - q)
    errors.append(e)
    claimed.append(result.error)
    if result.confidence > 0.5 {
      confident += 1
      if e > worst {
        worst = e
        worstFrame = ms.count
      }
    }
    if let map {
      if map.relativeError == 0 {
        #expect(map.metres.allSatisfy { $0 == 0 })
        #expect(map.possibleObstacles?.contains { $0 > 0 } == true)
        warningPictures += 1
        return
      }
      maps += 1
      for (i, d) in map.metres.enumerated() where d > 0 {
        let col = (2 * (i % map.width) + 1) * view.depth.width / (2 * map.width)
        let row = (2 * (i / map.width) + 1) * view.depth.height / (2 * map.height)
        let z = view.depth.metres[row * view.depth.width + col]
        if z > 0 {
          depths.append(Double(abs(d - z) / z))
          depthClaims.append(map.relativeError)
        }
      }
    }
  }
  func percentile(_ a: [Double], _ p: Double) -> Double {
    a.isEmpty ? .infinity : a.sorted()[Int(Double(a.count - 1) * p)]
  }
  func report(_ name: String) throws {
    if let path = ProcessInfo.processInfo.environment["TRACK_OUT"] {
      try csv.write(toFile: path + "/" + name + ".csv", atomically: true, encoding: .utf8)
    }
    func rms(_ v: [Double]) -> Double {
      v.isEmpty ? .infinity : sqrt(v.reduce(0) { $0 + $1 * $1 } / Double(v.count))
    }
    print(
      name, "frames", ms.count, "poses", errors.count, "confident", confident,
      "median/p95/worst", percentile(errors, 0.5), percentile(errors, 0.95), worst, "at",
      worstFrame,
      "RMS actual/claimed", rms(errors), rms(claimed),
      "ms mean/p95/max", ms.reduce(0, +) / Double(ms.count), percentile(ms, 0.95), ms.max()!,
      "maps", maps, depths.count, percentile(depths, 0.5), percentile(depths, 0.95),
      "depth RMS actual/claimed", rms(depths), rms(depthClaims))
  }
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["TRACK_OUT"] != nil))
func simulatedFlights() async throws {
  var warnings = 0
  for id in 0..<8 {
    let world = SimulatedWorld(home: id, seed: UInt64(101 + id))
    let tracker = DroneTracker()
    try await tracker.begin(scan: world.spinScan(rgb: false), profile: SimulatedWorld.profile)
    var log = FlightLog()
    var rng = UInt32(500 + id)
    for i in 0...150 {
      let t = Double(i) / 15
      let a = t * .pi / 5
      let pose = SimulatedWorld.pose(
        at: [0.48 * sin(a), 1.24 + 0.12 * sin(2 * a), -0.32 * (1 - cos(a))], yaw: a,
        pitch: -0.08 * sin(a))
      var view = world.render(camera: pose, time: t + 0.08 + 0.01 * sin(a * 7), rgb: false)
      let gain = 0.86 + 0.17 * sin(a * 2)
      var pixels = view.picture.luma
      for j in pixels.indices {
        rng = rng &* 1_664_525 &+ 1_013_904_223
        let noise = Int(rng >> 29) - 4
        let block = ((j % 480) / 8 + (j / 480) / 8 + i) % 3 - 1
        pixels[j] = UInt8(clamping: (Int(Double(pixels[j]) * gain) + noise + block * 2) / 4 * 4)
      }
      view.picture.luma = pixels
      view.picture.lens.fx *= 1.004
      view.picture.lens.fy *= 1.004
      let telemetry = Telemetry(
        receivedAt: t, flight: .flying, height: pose.position.y - 0.06 + 0.03 * cos(a),
        gimbalPitch: -0.08 * sin(a))
      await log.run(tracker, view, telemetry)
    }
    try log.report("home-\(id)")
    #expect(log.confident > 75)
    warnings += log.warningPictures
    #expect(log.maps >= 10 && log.maps <= 30)
    #expect(log.percentile(log.depths, 0.5) < log.percentile(log.depthClaims, 0.5))
    #expect(log.percentile(log.errors, 0.5) < 0.05)
    #expect(log.percentile(log.errors, 0.95) < 0.12)
    #expect(log.worst <= 0.2)
  }
  #expect(warnings > 0)
}
