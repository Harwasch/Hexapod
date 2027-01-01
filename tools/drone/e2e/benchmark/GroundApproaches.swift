#if SORTIE_GROUND_STUDY && !SORTIE_NO_GROUND
import DroneKit
import DroneSimulated
import Foundation
@testable import DroneTrack

/// Offline scoring only. A real tracker run supplies time-ordered camera
/// errors, including outages. No recorded truth is fed to a live pilot.
enum GroundApproaches {
  struct ErrorSample: Decodable {
    var offset: SIMD3<Double>?
    var rotation: SIMD4<Double>?
    let sigma, velocitySigma, age: Double
  }

  struct Shaft: FreeSpace {
    let time: Double
    func landingShaft(at p: SIMD3<Double>, halfExtents: SIMD3<Double>) -> LandingShaft {
      .clear(surfaceHeight: 0, seenAt: time)
    }
    func freeTravel(from start: SIMD3<Double>, along direction: SIMD3<Double>,
      halfExtents: SIMD3<Double>, limit: Double) -> Double { 0 }
  }

  static func product(_ a: SIMD4<Double>, _ b: SIMD4<Double>) -> SIMD4<Double> {
    SIMD4(a.w*b.x + b.w*a.x + a.y*b.z - a.z*b.y,
      a.w*b.y + b.w*a.y + a.z*b.x - a.x*b.z,
      a.w*b.z + b.w*a.z + a.x*b.y - a.y*b.x,
      a.w*b.w - a.x*b.x - a.y*b.y - a.z*b.z)
  }

  struct Scene: Decodable {
    let floor, object, reference: String
    let height: Double
    let seed, pitch: Int
    let speed: Double
    var angle: Double { Double(pitch) * .pi / 180 }
    var distance: Double { height / tan(-angle) }
  }

  static func expose(_ scene: Scene, _ object: String, _ time: Double, _ x: Double,
    _ distance: Double, _ angle: Double, _ height: Double, _ seed: Int, _ codec: Codec)
    throws -> SpinScan.Keyframe
  {
    var key = GroundStudy.render(scene.floor, object, scene.seed, height, time, x, pitch: angle,
      ahead: distance, surround: false)
    var sensor = try VirtualCamera(seed: UInt64(seed))
    if object == "blur" || (time >= 8 && scene.speed > 0) {
      var previous = key
      previous.picture.time -= 0.1
      previous.depth.camera.position.z += scene.speed * 0.1
      if object == "blur" { previous.depth.camera.position.x -= 0.45 }
      _ = try sensor.expose(previous)
    }
    let raw = try sensor.expose(key, outdoor: object == "sun", dim: object == "dim").0
    guard let decoded = try codec.roundtrip(raw).1 else { throw DroneFailure.notConnected }
    key.picture = decoded
    return key
  }

  static func reference(_ s: Scene, index: Int, codec: Codec) throws -> SpinScan.Keyframe {
    // The simulated phone has eight downward captures on a 10 cm
    // circle at 2.05 m. The aircraft pitch stop does not apply to it.
    let theta = Double(index) * .pi / 4
    let x = 0.10 * sin(theta)
    let seed = s.seed * 73 + index
    var key = try expose(s, s.object == "moved" ? "mat" : "clean", 0.08 * Double(index + 1),
      x, -0.10 * cos(theta), -Double.pi / 2,
      2.05, seed, codec)
    let original = key.depth.metres
    key.depth.width = 96
    key.depth.height = 54
    key.depth.positionBound = 0.012
    key.depth.relativeError = 0.012
    key.depth.metres = []
    var noise = UInt64(seed)
    for y in 0..<54 {
      for x in 0..<96 {
        noise = noise &* 6364136223846793005 &+ 1
        let value = original[(5 * y + 2) * 480 + 5 * x + 2]
        let scale = Float(noise >> 40) / 16777216
        key.depth.metres.append(scale < 0.05 ? 0 : value * (1 + 0.012 * (2 * scale - 1)))
      }
    }
    return key
  }

  static func estimate(_ key: SpinScan.Keyframe, _ e: ErrorSample, speed: Double) -> PoseEstimate {
    guard let offset = e.offset, let rotation = e.rotation
    else { return PoseEstimate(time: key.picture.time, state: .lost) }
    var camera = key.depth.camera
    camera.position += offset
    camera.rotation = product(camera.rotation, rotation)
    return PoseEstimate(time: key.picture.time, state: .locked, body: Pose(position: camera.position,
      rotation: [0, 0, 0, 1]), camera: camera, velocity: [0, 0, -speed],
      error: e.sigma, confidence: 0.9, velocityError: e.velocitySigma)
  }

  struct Results {
    var first = -1.0, age = -1.0
    var counts: [String: Int] = [:]
    var cpu = 0, elapsed = 0, total = 0
    var seen = 0, fits = 0, resolves = 0, mapped = 0, overlap = 0, unique = 0
    var minWidth = 10.0, maxWidth = 0.0
    var status: String {
      first >= 0 ? "matched" : counts.keys.sorted().max { counts[$0]! < counts[$1]! }!
    }

    // Measure three necessary conditions independently on the reported
    // pose. Use the maximum allowed match uncertainty for this diagnostic.
    // The actual check projects again after fitting. These counts never
    // enter a decision.
    mutating func geometry(_ frame: CameraFrame, _ fix: PoseEstimate, _ age: Double,
      _ pad: SpinPad?, _ bound: Double)
    {
      let profile = SimulatedWorld.profile
      guard (0...0.15).contains(age), fix.preciseCameraLock(age: age),
        let brake = profile.fullStick?.braking, let camera = fix.camera,
        let y = pad?.height(at: .zero) else { return }
      let centre = SIMD3(0, y, 0)
      let width = sqrt((profile.halfExtents * profile.halfExtents).sum()) + 0.08
        + fix.sweepBound(age: age, speed: 0, braking: brake,
          wind: profile.wind) + 0.05 + bound
      minWidth = min(minWidth, width)
      maxWidth = max(maxWidth, width)
      seen += 1
      let shape = pad?.surface(centre: centre, width: width, top: camera.position.y + width)
      let vertical = bound + 0.04 + (shape.map { $0.relief + $0.error } ?? 0.10)
      let visible = LandingCoverage(frame: frame, pose: fix, centre: centre, halfWidth: width,
        verticalError: vertical)?.full == true
      let d = camera.position - centre
      let forward = camera.padRotate([0, 0, -1])
      let depth = -(forward * d).sum()
      let f = min(Double(frame.width) * frame.lens.fx, Double(frame.height) * frame.lens.fy)
      let enough = 0.002 * f * d.y / (sqrt((d * d).sum()) * depth) >= 0.15
      if visible { fits += 1 }
      if enough { resolves += 1 }
      if shape != nil { mapped += 1 }
      if visible && enough && shape != nil { overlap += 1 }
    }
  }

  static func trial(_ scene: Scene, _ check: LandingCheck, _ errors: [ErrorSample],
    _ pad: SpinPad?, _ bound: Double, object: String, codec: Codec) throws -> Results
  {
    var detector = check, result = Results()
    let start = scene.seed % (errors.count - 29)
    for i in 0..<30 {
      let e = errors[start + i]
      let t = 8 + Double(i) / 10
      let d = scene.distance + scene.speed * (1.5 - Double(i) / 10)
      let key = try expose(scene, object, t, 0, d, scene.angle, scene.height,
        scene.seed * 73 + 10 + i, codec)
      let fix = estimate(key, e, speed: scene.speed)
      let cpu = GroundStudy.cpuMicroseconds()
      let wall = DispatchTime.now().uptimeNanoseconds
      let item = detector.observe(key.picture, pose: fix, now: t + e.age,
        telemetry: Telemetry(receivedAt: t, flight: .flying), profile: SimulatedWorld.profile,
        map: Shaft(time: t), since: 1)
      result.elapsed = max(result.elapsed, Int((DispatchTime.now().uptimeNanoseconds - wall) / 1000))
      let used = GroundStudy.cpuMicroseconds() - cpu
      result.cpu = max(result.cpu, used)
      result.total += used
      let reason = item.searchRejection > 0 ? "search-\(item.searchRejection)"
        : item.firstVeto == 0 ? item.status.rawValue : "\(item.status.rawValue)-\(item.firstVeto)"
      result.counts[reason, default: 0] += 1
      if item.registered { result.unique += 1 }
      result.geometry(key.picture, fix, e.age, pad, bound)
      if result.first < 0, let proof = item.proofSince, item.view != nil, t + e.age <= 11 {
        result.first = t + e.age - 8
        result.age = t + e.age - proof
      }
    }
    return result
  }

  static func run(_ mode: String, _ python: String, _ script: String) throws {
    let env = ProcessInfo.processInfo.environment
    guard let path = env["GROUND_ERRORS"], let tasks = env["GROUND_SCENES"]
    else { throw DroneFailure.unsupported }
    let errors = try JSONDecoder().decode([ErrorSample].self, from: Data(contentsOf: URL(fileURLWithPath: path)))
    let scenes = try JSONDecoder().decode([Scene].self, from: Data(contentsOf: URL(fileURLWithPath: tasks)))
    guard errors.count >= 30 else { throw DroneFailure.unsupported }
    // Conditional on obtaining a stopped high-quality fix. Use recorded
    // perturbations here too. If there is no such fix report spin fallback.
    let tight = errors.filter { $0.offset != nil && $0.sigma * 3 <= 0.05 && (0...0.15).contains($0.age) }
    let codec = try Codec("-", python, script, colour: true)
    print("seed,floor,height,pitch,reference,speed,object,seconds,age,status,cpu,us,paired,total,seen,fits,resolves,mapped,overlap,unique,minWidth,maxWidth,counts")
    for scene in scenes {
      let keys = try (0..<8).map { try reference(scene, index: $0, codec: codec) }
      let scan = SpinScan(vertices: [], triangles: [], keyframes: keys,
        launch: Pose(position: .zero, rotation: [0, 0, 0, 1]))
      let pad = SpinPad(frames: keys, home: .zero, limit: 0.012)
      var detector = LandingCheck(scan: scan, hardRangeLimit: 0.012)
      var bound = 0.012, source = "spin"
      let empty = scene.object == "moved" ? "mat" : "clean"
      if !tight.isEmpty && scene.reference == "climb" {
        let key = try expose(scene, empty, 6, 0, 0, GroundStudy.nadir, 2.20, scene.seed * 73 + 9, codec)
        let fix = estimate(key, tight[scene.seed % tight.count], speed: 0)
        if detector.learnClimb(key.picture, pose: fix,
          telemetry: Telemetry(receivedAt: 6, flight: .flying), since: 1) {
          bound = fix.positionBound(age: 0)
          source = "climb"
        }
      }
      func emit(_ object: String, _ r: Results, _ paired: Double) {
        let counts = r.counts.keys.sorted().map { "\($0)=\(r.counts[$0]!)" }.joined(separator: "|")
        print("\(scene.seed),\(scene.floor),\(scene.height),\(scene.pitch),\(source),\(scene.speed),"
          + "\(object),\(r.first),\(r.age),\(r.status),\(r.cpu),\(r.elapsed),\(paired),"
          + "\(r.total),\(r.seen),\(r.fits),\(r.resolves),\(r.mapped),\(r.overlap),\(r.unique),"
          + "\(r.minWidth),\(r.maxWidth),\(counts)")
      }
      let r = try trial(scene, detector, errors, pad, bound, object: scene.object, codec: codec)
      if scene.object != "clean" {
        let pair = try trial(scene, detector, errors, pad, bound, object: empty, codec: codec)
        emit(scene.object, r, pair.first)
        if mode == "sample" { emit("clean", pair, -1) }
      } else { emit(scene.object, r, -1) }
    }
    try codec.finish()
  }
}
#endif
