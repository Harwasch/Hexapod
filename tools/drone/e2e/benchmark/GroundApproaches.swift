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
    var angle: Double { pitch == -85 ? GroundStudy.nadir : Double(pitch) * .pi / 180 }
    var distance: Double { pitch == -85 ? 0 : 0.94 * height }
  }

  static func expose(_ scene: Scene, _ object: String, _ time: Double, _ x: Double,
    _ distance: Double, _ angle: Double, _ height: Double, _ seed: Int, _ codec: Codec)
    throws -> SpinScan.Keyframe
  {
    var key = GroundStudy.render(scene.floor, object, scene.seed, height, time, x, pitch: angle,
      ahead: distance, surround: true)
    var sensor = try VirtualCamera(seed: UInt64(seed))
    if object == "blur" || scene.speed > 0 {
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

  static func reference(_ s: Scene, index: Int, similar: Bool, codec: Codec) throws -> SpinScan.Keyframe {
    // The simulated phone has eight downward captures on a 10 cm
    // circle at 2.05 m. The aircraft pitch stop does not apply to it.
    let theta = Double(index) * .pi / 4
    let x = similar ? 0.003 : 0.10 * sin(theta)
    let seed = s.seed * 73 + index
    var key = try expose(s, s.object == "moved" ? "mat" : "clean", 0.08 * Double(index + 1),
      x, similar ? s.distance : -0.10 * cos(theta), similar ? s.angle : -Double.pi / 2,
      similar ? s.height : 2.05, seed, codec)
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

  static func trial(_ scene: Scene, _ scan: SpinScan, _ errors: [ErrorSample],
    object: String, codec: Codec) throws -> (Double, Double, String, Int, Int, Double, Double, String)
  {
    var detector = LandingCheck(scan: scan, hardRangeLimit: 0.012)
    var reduced = detector
    var diagnostic = -1.0
    var first = -1.0, age = -1.0
    var history = LandingHistory()
    var patch = -1.0
    var patchCounts: [String: Int] = [:]
    let pad = SpinPad(frames: Array(scan.keyframes.prefix(8)), home: .zero, limit: 0.012)
    let reference = scan.keyframes.last!
    let y = pad?.height(at: .zero) ?? .nan
    let square = pad?.surface(centre: [0, y, 0], width: 0.40, top: scene.height + 0.4)
    var counts: [String: Int] = [:]
    var maxCPU = 0, maxElapsed = 0
    let start = scene.seed % (errors.count - 29)
    for i in 0..<30 {
      let e = errors[start + i]
      let t = 2 + Double(i) / 10
      let d = scene.distance + scene.speed * (1.5 - Double(i) / 10)
      let key = try expose(scene, object, t, 0, d, scene.angle, scene.height,
        scene.seed * 73 + 10 + i, codec)
      var fix = PoseEstimate(time: t, state: .lost)
      if let offset = e.offset, let rotation = e.rotation {
        var camera = key.depth.camera
        camera.position += offset
        camera.rotation = product(camera.rotation, rotation)
        fix = PoseEstimate(time: t, state: .locked, body: Pose(position: camera.position,
          rotation: [0, 0, 0, 1]), camera: camera, velocity: [0, 0, -scene.speed],
          error: e.sigma, confidence: 0.9, velocityError: e.velocitySigma)
      }
      let cpu = GroundStudy.cpuMicroseconds()
      let wall = DispatchTime.now().uptimeNanoseconds
      let result = detector.observe(key.picture, pose: fix, now: t + e.age,
        telemetry: Telemetry(receivedAt: t, flight: .flying), profile: SimulatedWorld.profile,
        map: Shaft(time: t), since: 1)
      maxElapsed = max(maxElapsed, Int((DispatchTime.now().uptimeNanoseconds - wall) / 1000))
      maxCPU = max(maxCPU, GroundStudy.cpuMicroseconds() - cpu)
      counts[result.status.rawValue, default: 0] += 1
      if first < 0, let proof = result.proofSince, result.view != nil, t + e.age <= 5 {
        first = t + e.age - 2
        age = t + e.age - proof
      }
      // An independent, smaller diagnostic square reveals image failures
      // hidden by the flight envelope. Never supply it to the guard.
      if patch < 0, let square, let pad {
        let comparison = LandingCheck.inspect(key.picture, pose: fix, now: t + e.age,
          reference: reference, surface: square, drift: 0.012, pad: pad)
        let failure = comparison.statistics.failure
        let label = comparison.view == nil ? String(failure) : "clear"
        patchCounts[label, default: 0] += 1
        let proof = history.record(key.picture, now: t + e.age, area: comparison.view?.surface,
          changed: failure >= 4)
        if proof.since != nil && t + e.age <= 5 { patch = t + e.age - 2 }
      }
      if scene.object == "clean", diagnostic < 0 {
        // Counterfactual sensor improvement on the same decoded pictures.
        // Preserve lock outages and the recorded age. This track never
        // enters the scored decision or the pilot.
        var better = fix
        if let offset = e.offset, let q = e.rotation {
          var camera = key.depth.camera
          camera.position += offset * 0.25
          let v = q * (q.w < 0 ? -0.25 : 0.25) + SIMD4<Double>(0, 0, 0, 0.75)
          camera.rotation = product(camera.rotation, v / sqrt((v * v).sum()))
          better.camera = camera
          better.body?.position = camera.position
          better.error = max(0.01, e.sigma * 0.25)
        }
        let alternate = reduced.observe(key.picture, pose: better, now: t + e.age,
          telemetry: Telemetry(receivedAt: t, flight: .flying), profile: SimulatedWorld.profile,
          map: Shaft(time: t), since: 1)
        if alternate.view != nil && t + e.age <= 5 { diagnostic = t + e.age - 2 }
      }
      if first >= 0 && patch >= 0 && (scene.object != "clean" || diagnostic >= 0) { break }
    }
    let status = counts.keys.sorted().max { counts[$0]! < counts[$1]! }!
    let reason = patchCounts.keys.sorted().max { patchCounts[$0]! < patchCounts[$1]! } ?? "depth"
    return (first, age, first >= 0 ? "matched" : status, maxCPU, maxElapsed, diagnostic, patch, reason)
  }

  static func run(_ mode: String, _ python: String, _ script: String) throws {
    let env = ProcessInfo.processInfo.environment
    guard let path = env["GROUND_ERRORS"], let tasks = env["GROUND_SCENES"]
    else { throw DroneFailure.unsupported }
    let errors = try JSONDecoder().decode([ErrorSample].self, from: Data(contentsOf: URL(fileURLWithPath: path)))
    let scenes = try JSONDecoder().decode([Scene].self, from: Data(contentsOf: URL(fileURLWithPath: tasks)))
    guard errors.count >= 30 else { throw DroneFailure.unsupported }
    let codec = try Codec("-", python, script, colour: true)
    print("seed,floor,height,pitch,reference,speed,object,seconds,age,status,cpu,us,paired,reduced,patch,reason")
    for scene in scenes {
      var keys = try (0..<8).map { try reference(scene, index: $0, similar: false, codec: codec) }
      if scene.reference == "similar" {
        keys.append(try reference(scene, index: 8, similar: true, codec: codec))
      }
      let scan = SpinScan(vertices: [], triangles: [], keyframes: keys,
        launch: Pose(position: .zero, rotation: [0, 0, 0, 1]))
      let result = try trial(scene, scan, errors, object: scene.object, codec: codec)
      var paired = -1.0
      if mode == "sequences" && scene.object != "clean" {
        paired = try trial(scene, scan, errors, object: scene.object == "moved" ? "mat" : "clean",
          codec: codec).0
      }
      print("\(scene.seed),\(scene.floor),\(scene.height),\(scene.pitch),\(scene.reference),\(scene.speed),"
        + "\(scene.object),\(result.0),\(result.1),\(result.2),\(result.3),\(result.4),\(paired),\(result.5),\(result.6),\(result.7)")
    }
    try codec.finish()
  }
}
#endif
