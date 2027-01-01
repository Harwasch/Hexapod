import DroneKit
import DroneSimulated
import Foundation

/// Simulated 4K feature correspondences. A pixel must project onto an
/// earlier return, at a compatible depth. The disparity error increases
/// quadratically with distance and inversely with transverse travel.
struct Stereo {
  struct Witness {
    let origin, right, up, front: P
    let depths: [Float]
    init(_ d: DepthView) {
      origin = d.camera.position
      right = d.camera.rotate(P(1, 0, 0))
      up = d.camera.rotate(P(0, 1, 0))
      front = d.camera.rotate(P(0, 0, -1))
      depths = d.metres
    }
  }
  var history = [Witness]()
  var anchors = [Witness]()
  static let width = 96, height = 54

  static func lower(_ z: Double, baseline: Double, focal: Double) -> Double {
    guard z > 0, z.isFinite, baseline >= 0.15, baseline.isFinite, focal > 0, focal.isFinite else {
      return 0
    }
    // Relative displacement precision of a short, tracked baseline.
    let sigma = 0.005 + (0.015 + z * 0.75 / focal) / baseline
    return sigma <= 0.15 ? z / (1 + 3 * sigma) : 0
  }

  mutating func sample(
    _ world: SimulatedWorld, truth: Pose, estimate: Pose,
    bound: Double, time: Double, handheld: Bool = false, glare: Bool = false
  ) -> DepthView {
    let w = Self.width
    let h = Self.height
    var d = world.depth(camera: truth, width: w, height: h, time: time)
    let current = Witness(d)
    let fx = Double(w) * d.lens.fx
    let fy = Double(h) * d.lens.fy
    let cx = Double(w) * d.lens.cx
    let cy = Double(h) * d.lens.cy
    d.camera = estimate
    d.positionBound = bound
    d.texture = glare ? 0.12 : 0.72
    let pad =
      !handheld && current.front.y < -0.94 && (current.origin - world.launch.position).norm < 3
    d.relativeError = handheld ? 0.008 : pad ? 0.014 : 0.025
    var ranges = [Float](repeating: 0, count: w * h)
    var confidence = ranges
    // Keep launch keyframes. A long straight leg has nearly zero
    // transverse baseline in the centre of the image. Discarding the
    // off-axis references leaves a blind hole precisely on that line.
    let compatible = history.reversed().filter {
      ($0.origin - current.origin).norm >= 0.15 && ($0.front * current.front).sum() > 0.3
    }
    var near = Array(compatible.prefix(6))
    near += anchors.filter { ($0.front * current.front).sum() > 0.3 }
    near += compatible.dropFirst(6).enumerated().compactMap { i, w in i % 4 == 0 ? w : nil }
    for i in d.metres.indices {
      let z = Double(d.metres[i])
      guard z > 0 else { continue }
      let u = (Double(i % w) + 0.5 - cx) / fx
      let v = (Double(i / w) + 0.5 - cy) / fy
      let ray = current.front + current.right * u - current.up * v
      let unit = ray / ray.norm
      let hit = current.origin + ray * z
      var baseline = 0.0
      for prior in near {
        let offset = prior.origin - current.origin
        let b = offset.cross(unit).norm
        guard b > baseline else { continue }
        let point = hit - prior.origin
        let depth = (point * prior.front).sum()
        guard depth > 0 else { continue }
        let x = cx + fx * (point * prior.right).sum() / depth
        let y = cy - fy * (point * prior.up).sum() / depth
        guard x >= 0, x < Double(w), y >= 0, y < Double(h) else { continue }
        let nearest = Double(prior.depths[Int(y) * w + Int(x)])
        guard nearest > 0 else { continue }
        if abs(nearest - depth) >= 0.04 * depth {
          // Inverse depth is affine over a planar patch. At grazing
          // angles nearest-neighbour lookup loses even a flat floor.
          guard x >= 0.5, y >= 0.5, x < Double(w) - 0.5, y < Double(h) - 0.5 else { continue }
          let a = Int(x - 0.5)
          let b = Int(y - 0.5)
          let f = x - 0.5 - Double(a)
          let g = y - 0.5 - Double(b)
          let k = b * w + a
          let d0 = 1 / Double(prior.depths[k])
          let d1 = 1 / Double(prior.depths[k + 1])
          let d2 = 1 / Double(prior.depths[k + w])
          let d3 = 1 / Double(prior.depths[k + w + 1])
          let inverse = (d0 * (1 - f) + d1 * f) * (1 - g) + (d2 * (1 - f) + d3 * f) * g
          guard abs(inverse * depth - 1) < 0.001,
            abs(d0 + d3 - d1 - d2) * depth < 0.001
          else { continue }
        }
        baseline = b
        if baseline >= 2 { break }
      }
      let lower = Self.lower(z, baseline: baseline, focal: 3840 * d.lens.fx)
      // LiDAR in the phone sweep is independent of stereo. A matched
      // distant surface provides a lower bound even when too far to map.
      ranges[i] = Float(handheld && z * ray.norm <= 5 ? z * 0.96 : lower)
      confidence[i] = ranges[i] > 0 && !glare ? 0.95 : 0
      // Only report a hit when the matched disparity supports the
      // declared relative error. Clear ranges can extend farther.
      let precise = handheld ? z * ray.norm <= 5 : lower >= z / (1 + 3 * d.relativeError)
      let noise = handheld ? 0 : (pad ? 0.006 : 0.012) * sin(Double(i) * 55.17 + time * 43)
      d.metres[i] = precise && !glare ? Float(z * (1 + noise)) : 0
    }
    if history.last.map({
      ($0.origin - current.origin).norm > 0.35 || ($0.front * current.front).sum() < 0.92
    }) ?? true {
      history.append(current)
      if history.count > 80 { history.removeFirst() }
    }
    if handheld { anchors.append(current) }
    d.clearRanges = ClearRanges(metres: ranges, confidence: confidence)
    return d
  }

  /// A person walks pairs of overlapping views around the pad. Skip any
  /// position without an unobstructed walk to it in the simulated scene.
  mutating func sweep(_ world: SimulatedWorld, scan: inout SpinScan) {
    let room = min(world.space.outline[2].x, world.space.outline[2].y)
    let radii = room > 14 ? [3.5, 11.0] : [min(3.5, 0.48 * room)]
    // Record pad-facing keyframes on the walk where a usable baseline
    // actually fits. A later return still requires per-pixel matching.
    let padRadius = min(1.94, room - 0.18)
    let padViews = room <= 14 && padRadius > 1.35
    for radius in radii + (padViews ? [padRadius] : []) {
      let pad = padViews && radius == padRadius
      for i in 0..<8 {
        let yaw = Double(i) * Double.pi / 4
        let forward = P(sin(yaw), 0, -cos(yaw))
        let right = P(cos(yaw), 0, sin(yaw))
        for pitch in pad ? [-0.81] : radius > 4 ? [0.0] : [0.0, -0.54, 0.52] {
          let offsets = pad ? [0.0] : radius < 2 ? [-0.45, 0.45] : [-1.5, -0.5, 0.5, 1.5]
          for offset in offsets {
            let p = world.launch.position + P(0, 1.97, 0) - radius * forward + offset * right
            let head = world.launch.position + P(0, 1, 0)
            guard abs(p.x) < world.space.outline[2].x, abs(p.z) < world.space.outline[2].y,
              !world.boxes.dropFirst().contains(where: {
                $0.intersects(from: head, to: p - P(0, 1, 0), halfExtents: P(0.32, 1, 0.32))
              })
            else { continue }
            let pose = SimulatedWorld.pose(at: p, yaw: yaw, pitch: pitch)
            let time = Double(scan.keyframes.count) * 0.5
            let d = sample(
              world, truth: pose, estimate: world.phonePose(pose, time: time), bound: 0.06, time: time, handheld: true)
            let picture = world.render(camera: pose, width: 96, height: 54, time: time, rgb: false)
              .picture
            scan.keyframes.append(.init(picture: picture, depth: d))
          }
        }
      }
    }
  }
}
