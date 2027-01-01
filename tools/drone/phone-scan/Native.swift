import Capture
import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore
@testable import DroneSupport

// Native planar target. Render measurements from physical poses before
// perturbing the reported camera, intrinsics or depth. No identity labels.
@Test func nativeRetentionKeepsEnds() throws {
  var c = SpinCapture(origin: 0)
  let grey = [UInt8](repeating: 128, count: 1920 * 1440)
  for i in 0..<80 {
    c.thinNative()
    let frame = CaptureFrame(
      index: i, timestamp: Double(i), transform: [1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1],
      intrinsics: [1414, 0, 960, 0, 1414, 720, 0, 0, 1], imageWidth: 1920, imageHeight: 1440,
      trackingState: "normal", depth: nil)
    try c.append(frame, luma: grey)
  }
  #expect(c.frames.first?.picture.time == 0 && c.frames.last?.picture.time == 79)
  #expect(c.frames.count <= 34)
}

private func target(
  _ index: Int, seed: Int, texture: Bool = true, span: Double? = nil,
  z: Double = 2, count: Int = 7
) -> SpinScan.Keyframe {
  let w = 1920
  let h = 1440
  let shift =
    span.map { $0 * 1414 / z * Double(index) / Double(count - 1) }
    ?? Double([0, 1, 2, 3, 2, 1, 0][index] * 40)
  var luma = [UInt8](repeating: 128, count: w * h)
  var state = UInt64(seed * 23 + index)
  for j in luma.indices {
    let x = j % w
    let y = j / w
    var id = UInt32((x + Int(shift.rounded())) / 3 + 8192 * (y / 3) + seed * 711)
    id = (id ^ (id >> 7)) &* 0x9e37_79b9
    id = (id ^ (id >> 16)) &* 0x85eb_ca6b
    state = state &* 6_364_136_223_846_793_005 &+ 1
    let b = texture ? 25 + Int((id >> 24) % 205) : 128
    luma[j] = UInt8(b + Int((state >> 32) % 7) - 3)
  }
  let cam = SimulatedWorld.pose(at: [shift * z / 1414, 0, 0], yaw: 0)
  let picture = CameraFrame(
    time: Double(index) / 2, width: w, height: h, luma: luma, lens: nativeLens)
  var values = [Float](repeating: Float(z), count: 256 * 192)
  for i in values.indices {
    state = state &* 6_364_136_223_846_793_005 &+ 1
    values[i] *= Float(1 + 0.012 * (Double(state >> 32) / 2_147_483_648 - 1))
  }
  return .init(
    picture: picture,
    depth: DepthView(
      time: picture.time, width: 256, height: 192, metres: values, lens: nativeLens, camera: cam,
      relativeError: 0.02))
}

@Test func nativeBiasAttacks() throws {
  let runs = Int(ProcessInfo.processInfo.environment["PHONE_STRESS"] ?? "1")!
  var results = [String: [Double]]()
  for seed in 1...runs {
    let physical = (0..<7).map { target($0, seed: seed) }
    let tap = physical.last!
    let pad = P(0, 0, -2)
    // A nominal phone without qualified calibration cannot claim these limits.
    let blind = SpinFit.register(Array(physical.dropLast()), placement: tap, pad: pad)
    #expect(blind.allSatisfy { $0.depth.launchBound == nil })
    for attack in [
      "clean", "scale1", "scale2", "drift", "loop", "alias", "focal", "bias", "combined", "held",
    ] {
      var frames = physical
      for i in frames.indices {
        if attack == "alias" && i == 0 {
          // Repeated wrong view at the seam, with the original AR and depth.
          frames[i].picture.luma =
            target(10, seed: seed, span: 560.0 / 1414, count: 11).picture.luma
        }
        var d = frames[i].depth
        let t = Double(6 - i)
        if ["scale1", "scale2", "combined"].contains(attack) {
          // Keep the pad fixed. Scaling about the first camera instead would
          // test only the short track and erase the common placement error.
          let factor = attack == "scale1" ? 1.01 : 1.02
          d.camera.position = pad + (d.camera.position - pad) * factor
        }
        if ["drift", "combined"].contains(attack) {
          d.camera.position += t * P(0.002, -0.001, 0.0005)
          d.camera.rotation = [0, sin(t * 0.0005), 0, cos(t * 0.0005)]
        }
        if attack == "loop" && i == 0 || attack == "held" && i == 4 {
          d.camera.position.x += 0.32
        }
        if attack == "focal" || attack == "combined" {
          d.lens.fx *= 1.01
          d.lens.fy *= 1.01
          frames[i].picture.lens = d.lens
        }
        if attack == "bias" || attack == "combined" {
          d.metres = d.metres.map { $0 * 1.01 }
        }
        frames[i].depth = d
      }
      let ref = frames.removeLast()
      var model = SpinFit.Calibration.stress
      model.report = { i, terms in
        if attack == "clean" { print("terms", seed, i, terms) }
      }
      let fit = SpinFit.register(frames, placement: ref, pad: pad, calibration: model)
      var ratios = [Double]()
      for i in fit.indices {
        guard let b = fit[i].depth.launchBound else { continue }
        #expect(i != 4)
        if attack == "held" || attack == "loop" || attack == "alias" {
          #expect(i != 0 && attack != "held")
        }
        let reported = fit[i].depth.camera
        let truth = physical[i].depth.camera
        var worst = 0.0
        for dx in [-1.0, 1] {
          for dz in [-1.0, 1] {
            for dy in [-1.0, 2.32] {
              let p = pad + P(dx, dy, dz)
              var ray = p - truth.position
              if attack == "focal" || attack == "combined" {
                ray.x /= 1.01
                ray.y /= 1.01
              }
              if attack == "bias" || attack == "combined" { ray *= 1.01 }
              let q = reported.position + reported.rotateRay(ray)
              worst = max(worst, SpinRegistration.length(q - p))
            }
          }
        }
        ratios.append(worst / b)
        print("stress", attack, seed, i, worst, b, worst / b)
      }
      if attack == "clean" { #expect(!ratios.isEmpty) }
      results[attack, default: []] += ratios
    }
  }
  for (attack, rs) in results.sorted(by: { $0.key < $1.key }) {
    let outside = rs.filter { $0 > 1 }.count
    print("coverage", attack, rs.count, outside, rs.max() ?? -1)
    #expect(outside * 100 <= rs.count && (rs.max() ?? 0) <= 2)
  }
}

/// A guard call is a measurement of the requested region, not a substitute
/// pose for a scan. Use a pad-centred hull enclosing the recorded requests.
struct Column {
  var side = 0.0
  var top = 0.0
  var count = 0
  init(_ root: String, _ name: String, _ w: SimulatedWorld) throws {
    let n = name == "homes" ? 8 : 18
    for seed in 1...n {
      let path = root + "/\(name)-\(seed)/sweeps.txt"
      let text = try String(contentsOfFile: path, encoding: .utf8)
      for line in text.split(separator: "\n") {
        let r = line.split(separator: " ").compactMap { Double($0) }
        guard r.count == 14 else { throw CaptureError.invalidFrame }
        // Launch ticks also test residual momentum along other directions.
        guard r[13] == 1.32 else { continue }
        let p = P(r[1], r[2], r[3]) - w.launch.position
        side = max(side, abs(p.x) + r[10], abs(p.z) + r[12])
        top = max(top, p.y + r[11] + r[13])
        count += 1
      }
    }
    guard count > 0 else { throw CaptureError.incomplete }
    side = ceil(side * 100) / 100
    top = ceil(top * 100) / 100
  }
  func air(_ pad: P) -> [Key] {
    let lo = Key(pad - P(side, 0, side))
    let hi = Key(pad + P(side, top, side))
    var keys = [Key]()
    for x in lo.x...hi.x {
      for z in lo.z...hi.z {
        for y in (Key(pad - P(0, 0.032, 0) + P(0, 0.04, 0)).y + 1)...hi.y {
          keys.append(Key(x, y, z))
        }
      }
    }
    return keys
  }
}

private func gap(_ root: String, _ name: String) async throws {
  let env = ProcessInfo.processInfo.environment
  for seed in 1...(name == "homes" ? 8 : 18) {
    let site = try Site(name, seed: UInt64(seed))
    let world = site.world
    let pad = world.launch.position
    let column = try Column(root, name, world)
    let keys = column.air(pad)
    let native = seed <= Int(env["PHONE_NATIVE"] ?? "1")!
    // Reconstruct render positions upstream of the sensor. The registration
    // gets only noisy pictures, measured depth and reported transforms.
    let physical = try stressed(site.padWalk(), world: world, b: 0)
    let input = physical.keyframes.map {
      nativePhoneSensor(world, $0.depth.camera, $0.depth.time, image: native)
    }
    let tap = nativePhoneSensor(
      world, SimulatedWorld.pose(at: pad + P(0, 0.718, 0), yaw: 0, pitch: -.pi / 2),
      Double(input.count) / 2, image: native)
    var volume = Volume(space: world.space, launch: pad)
    volume.measurePlacement(tap.depth, floor: pad.y - 0.032)
    let columns = Set(keys.map { $0.column })
    let support = columns.filter { volume.pad.contains($0) && !volume.padObstacle.contains($0) }
      .count
    // Audit at the physical pose, keeping the sensor data. This is an
    // upper comparison only. Also isolate missing pixels from geometry.
    let perfect = zip(input, physical.keyframes).map { frame, real in
      var d = frame.depth
      d.camera = real.depth.camera
      return CellProof(d, error: 0, ranges: nil)
    }
    let dense = physical.keyframes.map { frame in
      var d = world.depth(camera: frame.depth.camera, lens: nativeLens, width: 256, height: 192)
      d.relativeError = 0.02
      for i in d.metres.indices {
        guard let p = d.sample(i), SpinRegistration.length(p - d.camera.position) <= 5 else {
          d.metres[i] = .nan
          continue
        }
      }
      return CellProof(d, error: 0, ranges: nil)
    }
    var physicalCount = 0
    var denseCount = 0
    // Zero additional uncertainty at reported poses, no veto applied.
    // Unlike a histogram, retain each voxel and the witnessing frame.
    let views = input.map { $0.depth }
    let proof = views.map { CellProof($0, error: 0, ranges: nil) }
    var rows = ""
    var any = 0
    for key in keys {
      if perfect.contains(where: { $0.covers(key, allowRanges: false) }) { physicalCount += 1 }
      if dense.contains(where: { $0.covers(key, allowRanges: false) }) { denseCount += 1 }
      var best = -1
      var witness = -1
      for i in views.indices where proof[i].covers(key, allowRanges: false) {
        var lo = 0
        var hi = 1001
        while hi - lo > 1 {
          let mid = (lo + hi) / 2
          if CellProof(views[i], error: Double(mid) / 1000, ranges: nil).covers(
            key, allowRanges: false)
          {
            lo = mid
          } else {
            hi = mid
          }
        }
        if lo > best {
          best = lo
          witness = i
        }
      }
      if best >= 0 { any += 1 }
      rows += "\(key.x) \(key.y) \(key.z) \(best) \(witness)\n"
    }
    try rows.write(
      toFile: root + "/\(name)-\(seed)/cells-mm.txt", atomically: true, encoding: .utf8)
    print(
      "gap", name, seed, column.side, column.top, keys.count, any, columns.count, support,
      physicalCount, denseCount)
    if native {
      // Replace the entire oracle scan before calling the same capture and
      // stereo entry point as the live harness. No true transforms survive.
      let scan = SpinScan(vertices: [], triangles: [], keyframes: input, launch: world.launch)
      for photos in [false, true] {
        let result = try registeredSpin(scan, placement: tap, pictures: photos)
        let valid = result.keyframes.compactMap { $0.depth.launchBound }
        let readings = result.keyframes.reduce(0) {
          $0 + $1.depth.metres.lazy.filter { $0 > 0 }.count
        }
        print("native", name, seed, photos ? "pictures" : "depth", input.count,
          valid.count, valid.min() ?? -1, readings)
        let explorer = DroneExplorer()
        do {
          try await explorer.begin(
            scan: result, space: world.space, profile: SimulatedWorld.profile, resume: nil)
          let snapshot = await explorer.freeSpace()
          let map = try #require(snapshot as? Volume)
          let openCells = keys.filter { map.state($0) == .free }.count
          print("nativeMap", name, seed, photos, openCells, result.triangles.count)
          if valid.isEmpty { #expect(openCells == 0) }
        } catch DroneFailure.refused(let reason) {
          print("nativeRefusal", name, seed, photos, reason, result.triangles.count)
        }
        if photos {
          #expect(result.keyframes.allSatisfy { $0.depth.pictureOnly })
          #expect(valid.isEmpty)
        }
      }
    }
  }
}

@Test func nativeGaps() async throws {
  guard let root = ProcessInfo.processInfo.environment["PHONE_GUARD"] else { return }
  try await withThrowingTaskGroup(of: Void.self) { group in
    for name in ["homes", "factory", "ranch"] { group.addTask { try await gap(root, name) } }
    try await group.waitForAll()
  }
}

// Is there a physical stereo floor? A fronto-parallel target isolates sampling.
// Search the whole accessible row, never a window around true disparity.
@Test func stereoPhysics() throws {
  guard ProcessInfo.processInfo.environment["PHONE_WALL"] == "1" else { return }
  for textured in [true, false] {
    for span in [0.30, 0.60, 1.25] {
      for z in [0.75, 2.0, 3.0] {
        let frames = (0...10).map {
          target($0, seed: 19, texture: textured, span: span, z: z, count: 11)
        }
        let first = frames[0].picture.luma
        let w = 1920
        var depths = [Double]()
        for y in [400, 720, 900] {
          for x in stride(from: 810, through: 1810, by: 200) {
            var curve = [(Double, Double)]()
            for frame in frames {
              let image = frame.picture.luma
              var costs = [Int]()
              for dx in 0...(x - 6) {
                var cost = 0
                for a in -6...6 {
                  for b in -6...6 {
                    let i = (y + a) * w + x + b
                    cost += abs(Int(first[i]) - Int(image[i - dx]))
                  }
                }
                costs.append(cost)
              }
              guard let best = costs.min(), best < 169 * 7, let shift = costs.firstIndex(of: best),
                !costs.indices.contains(where: { abs($0 - shift) > 2 && costs[$0] < best + 169 * 8 }
                )
              else { continue }
              curve.append((frame.depth.camera.position.x, Double(shift)))
            }
            guard curve.count >= 6, let end = curve.last, end.0 >= span - 1e-6 else { continue }
            let num = curve.reduce(0.0) { $0 + $1.0 * $1.1 }
            let den = curve.reduce(0.0) { $0 + $1.0 * $1.0 }
            guard num > 0 else { continue }
            depths.append(1414 * den / num)
          }
        }
        let optical = frames.map { f in
          var frame = f
          frame.depth.metres = frame.depth.metres.map { _ in .nan }
          frame.depth.pictureOnly = true
          return frame
        }
        let raw = SpinPictures.measure(optical).flatMap { $0.depth.metres.filter { $0 > 0 } }
        let errors = depths.map { abs($0 / z - 1) }
        print(
          "physics", textured, span, z, depths.count, errors.max() ?? -1, raw.count,
          raw.map { abs(Double($0) / z - 1) }.max() ?? -1)
        if !textured { #expect(depths.isEmpty && raw.isEmpty) }
        if textured && z == 2 { #expect(!depths.isEmpty && (errors.max() ?? 1) < 0.01) }
      }
    }
  }
}
