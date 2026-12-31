#if SORTIE_GROUND_STUDY && !SORTIE_NO_GROUND
import DroneKit
import DroneSimulated
import Foundation
@testable import DroneTrack

/// Simulated picture tests isolate the appearance veto. Only the renderer
/// receives physical poses. The check sees a perturbed fix and an earlier
/// ranged reference with its own calibration and uncertainty.
enum GroundStudy {
  static let floors = ["wood", "carpet", "tiles", "plain", "grass", "soil"]
  static let hazards = ["hand", "animal", "toy50", "wire5", "wire2", "glass", "paper", "rug"]
  static let controls = ["clean", "clean", "shade", "rotors", "dim", "blur", "lamp", "sun", "glare"]
  static let lens = SimulatedWorld.lens
  static let nadir = -1.48
  static let w = 480, h = 270

  static func texture(_ floor: String, _ x: Double, _ z: Double, _ seed: Int) -> Double {
    func grain(_ a: Double, _ b: Double) -> Double {
      var i = Int(floorRound(a)) &* 73856093 ^ Int(floorRound(b)) &* 19349663 ^ seed
      i = ((i >> 16) ^ i) &* 0x45d9f3b
      return Double((i ^ (i >> 16)) & 255) / 127.5 - 1
    }
    func floorRound(_ v: Double) -> Double { v.rounded(.down) }
    let g = grain(x * 93, z * 93)
    switch floor {
    case "wood":
      return 122 + 24 * sin(224 * x + 2 * sin(20 * z)) + 19 * g + 9 * grain(x * 8, z)
    case "carpet": return 112 + 35 * g + 11 * grain(22 * x, 22 * z)
    case "tiles":
      let grout = abs(x.remainder(dividingBy: 0.21)) < 0.003
        || abs(z.remainder(dividingBy: 0.21)) < 0.003
      return grout ? 67 : 142 + 13 * g
    case "plain": return 120
    case "grass": return 98 + 36 * grain(180 * x, 40 * z) + 22 * g
    default: return 105 + 25 * g + 24 * grain(26 * x, 26 * z)
    }
  }

  // Analytic floor intersections in metres. Thin wires use area coverage
  // across the projected pixel rather than rounding their width to a pixel.
  static func render(_ floor: String, _ kind: String, _ seed: Int, _ height: Double,
    _ time: Double, _ shift: Double, pitch: Double = nadir, ahead: Double = 0,
    surround: Bool = false) -> SpinScan.Keyframe
  {
    let pose = SimulatedWorld.pose(at: [shift, height, ahead], yaw: 0, pitch: pitch)
    let ca = cos(pitch), sa = sin(pitch)
    var rgb = [UInt8](repeating: 0, count: w * h * 3)
    var metres = [Float](repeating: 0, count: w * h)
    let a = Double(seed % 23) * 0.27
    let u = cos(a), v = sin(a)
    let distance = Double(seed % 7) * 0.031
    for j in 0..<h {
      let y = (lens.cy - (Double(j) + 0.5) / Double(h)) / lens.fy
      let range = -height / (sa + ca * y)
      let z = ahead + range * (sa * y - ca)
      let pitchM = range / (lens.fx * Double(w))
      for i in 0..<w {
        let x = shift + pitchM * (Double(i) + 0.5 - Double(w) * lens.cx)
        let dx = x * u + z * v - distance, dz = z * u - x * v
        let r2 = dx * dx + dz * dz
        let outside = surround && max(abs(x), abs(z)) > 0.63
        let base = texture(floor == "plain" && outside ? "wood" : floor, x, z, seed)
        var c = base, above = 0.0
        switch kind {
        case "hand":
          if abs(dx) < 0.047 && (abs(dz) < 0.05 ||
            (dz > 0 && dz < 0.13 && abs(dx.remainder(dividingBy: 0.019)) < 0.007))
          { c = 163; above = 0.04 }
        case "animal":
          if dx * dx + dz * dz * 0.25 < 0.011 { c = 61 + 12 * sin(x * 80); above = 0.18 }
        case "toy50": if r2 < 0.025 * 0.025 { c = 194; above = 0.05 }
        case "wire5", "wire2":
          let width = kind == "wire5" ? 0.005 : 0.002
          let d = abs(dx + 0.013 * sin(dz * 19))
          let fraction = max(0, min(width, pitchM, (width + pitchM) / 2 - d)) / pitchM
          if abs(dz) < 0.20 { c += (40 - c) * fraction }
        case "glass":
          if r2 < 0.0025 { c += (r2 > 0.0022 ? 23 : 4); above = 0.08 }
        case "paper": if abs(dx) < 0.05 && abs(dz) < 0.07 { c = 122 }
        case "mat", "moved":
          let offset = dx + (kind == "mat" ? 0 : 0.067)
          if abs(offset) < 0.23 && abs(dz) < 0.22 {
            c = 112 + 22 * sin(53 * offset) + 16 * sin(65 * dz)
          }
        case "camouflage": if abs(dx) < 0.05 && abs(dz) < 0.07 { c = 120 }
        case "rug":
          if abs(dx) < 0.23 && abs(dz) < 0.22 { c = texture(floor, x + 0.067, z, seed) }
        case "shade": if dx < 0.02 { c *= 0.68 }
        case "rotors":
          if abs(abs(dx) - 0.065) < 0.054 && abs(abs(dz) - 0.065) < 0.054 { c *= 0.76 }
        case "lamp": c *= 1.055
        case "sun": c *= 1.18
        case "glare": if r2 < 0.004 { c = 255 }
        default: break
        }
        let k = j * w + i
        metres[k] = Float(range * (1 - above / height))
        let value = UInt8(clamping: Int(c.rounded()))
        rgb[3 * k] = value
        rgb[3 * k + 1] = value
        rgb[3 * k + 2] = value
      }
    }
    return .init(picture: .init(time: time, width: w, height: h, luma: [], rgb: rgb, lens: lens),
      depth: .init(time: time, width: w, height: h, metres: metres, lens: lens, camera: pose,
        relativeError: 0.003))
  }

  static func cpuMicroseconds() -> Int {
    var stamp = timespec()
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &stamp)
    return stamp.tv_sec * 1_000_000 + stamp.tv_nsec / 1000
  }

  static func run(_ split: String, python: String, script: String) throws {
    if split == "sequences" || split == "sample" {
      try GroundApproaches.run(split, python, script)
      return
    }
    guard ["pilot", "tune", "unseen", "diagnose"].contains(split) else { throw DroneFailure.unsupported }
    let codec = try Codec("-", python, script, colour: true)
    print("split,floor,height,pitch,reference,seed,object,hazard,error,matched,clear,rms,worst,peak,bias,broad,cpu,us,failure")
    for (f, floor) in floors.enumerated() {
      for (j, height) in [2.0, 1.0, 0.5, 0.3, 1.2].enumerated() {
        if split == "pilot" && j > 1 { continue }
        for n in 0..<(split == "pilot" ? 2 : 12) {
          let group = split == "pilot" ? 7000 : split == "tune" ? 1000 : 9000
          let variation = n < 9 ? 10 * j + n : 50 + 3 * j + n - 9
          let seed = group + 100 * f + variation
          let shift = n < 9 && n % 3 == 2 ? 0.003 : 0
          let pitch = n < 3 ? nadir : -Double(45 + (n % 3) * 5) * .pi / 180
          let ahead = n < 3 ? 0.0 : height * 0.92
          let oldHeight = n < 9 && n % 3 == 1 ? height * 1.012 : height
          let earlier = render(floor, "clean", seed, oldHeight, 0, 0,
            pitch: n < 9 ? nadir : pitch, ahead: n < 9 ? 0 : ahead)
          let baseline = n < 9 ? "down" : "approach"
          var sensor = try VirtualCamera(seed: UInt64(seed))
          let raw = try sensor.expose(earlier).0
          guard let picture = try codec.roundtrip(raw).1 else { throw DroneFailure.notConnected }
          var depth = earlier.depth
          depth.positionBound = 0.006
          // A separate, coarser range sensor with bounded quantisation.
          depth.width = 96
          depth.height = 54
          depth.metres = []
          for row in 0..<depth.height {
            let offset = (5 * row + 2) * w + 2
            for col in 0..<depth.width {
              let z = earlier.depth.metres[offset + 5 * col]
              depth.metres.append((z * 1000).rounded() / 1000)
            }
          }
          let reference = SpinScan.Keyframe(picture: picture, depth: depth)
          for (k, kind) in (hazards + controls).enumerated() {
            if split == "diagnose" && kind != "clean" && kind != "rotors" { continue }
            let scene = render(floor, kind, seed, height, 1, shift, pitch: pitch, ahead: ahead)
            var optics = try VirtualCamera(seed: UInt64(seed * 137 + k))
            if kind == "blur" {
              var moving = scene
              moving.picture.time = 0.9
              moving.depth.camera.position.x -= 0.45
              _ = try optics.expose(moving)
            }
            let original = try optics.expose(scene, outdoor: kind == "sun", dim: kind == "dim").0
            guard let live = try codec.roundtrip(original).1 else { throw DroneFailure.notConnected }
            let error = [0.0, 0.015, -0.03, 0.0, -0.03, 0.03, 0.06, -0.09, 0.114, 0, 0, 0][n]
            let estimate = SimulatedWorld.pose(at: [shift + error, height, ahead], yaw: 0, pitch: pitch)
            let fix = PoseEstimate(time: 1, state: .locked, body: estimate, camera: estimate,
              velocity: .zero, error: max(0.01, abs(error) / 3), confidence: 0.9)
            // Isolate image veto with a supplied measured square. The guard
            // separately expands it for wind and braking during a whole flight.
            let surface = LandingSurface(source: .spin, centre: [shift + error, 0, 0],
              halfWidth: 0.30 + fix.positionBound(age: 0), error: 0.03, slope: 0, relief: 0.002,
              clearThrough: 3, minimumReturns: 2)
            let cpu = cpuMicroseconds()
            let start = DispatchTime.now().uptimeNanoseconds
            let result = LandingCheck.inspect(live, pose: fix, now: 1, reference: reference,
              surface: surface, drift: 0.006)
            let us = (DispatchTime.now().uptimeNanoseconds - start) / 1000
            let elapsed = cpuMicroseconds() - cpu
            let stats = result.statistics
            print("\(split),\(floor),\(height),\(Int((pitch * 180 / .pi).rounded())),\(baseline),\(seed),\(kind),\(k < hazards.count ? 1 : 0),\(error),"
              + "\(stats.matched),\(result.view == nil ? 0 : 1),\(stats.rms),\(stats.worstBlock),\(stats.peak),\(stats.bias),\(stats.broadBias),\(elapsed),\(us),\(stats.failure)")
          }
        }
      }
    }
    try codec.finish()
  }
}
#endif
