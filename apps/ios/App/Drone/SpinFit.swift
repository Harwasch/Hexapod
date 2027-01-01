import DroneKit
import Foundation

/// Gravity-aligned bundle of depth-backed landmarks. The final placement
/// picture fixes the coordinate frame. Pose priors regularise the fit only.
/// A disjoint set of feature tracks bounds every link back to placement.
enum SpinFit {
  typealias Frame = SpinScan.Keyframe
  typealias Feature = SpinRegistration.Feature
  struct Link {
    let a, b: Int
    var matches: [(Int, Int)]
  }
  struct Correction {
    var offset = World.zero
    var yaw = 0.0
    func turn(_ v: World) -> World {
      let c = cos(yaw)
      let s = sin(yaw)
      return World(c * v.x + s * v.z, v.y, c * v.z - s * v.x)
    }
    func apply(_ p: World, _ origin: World) -> World { origin + offset + turn(p - origin) }
    func pose(_ p: Pose) -> Pose {
      let q = p.rotation
      return Pose(
        position: p.position + offset,
        rotation: q * cos(yaw / 2) + SIMD4(q.z, q.w, -q.x, -q.y) * sin(yaw / 2))
    }
  }

  static func register(_ input: [Frame], placement: Frame, pad: World) -> [Frame] {
    var out = input
    for i in out.indices {
      out[i].depth.positionBound = nil
      out[i].depth.launchBound = nil
    }
    guard !input.isEmpty, input.count <= 120, placement.depth.usable,
      input.last!.depth.time < placement.depth.time,
      zip(input, input.dropFirst()).allSatisfy({ $0.depth.time < $1.depth.time })
    else { return out }
    // A single exposure has no independent tracks for bundle adjustment.
    if input.count == 1 {
      out[0].depth.positionBound = SpinRegistration(placement).bound(for: input[0])
      return out
    }
    let frames = input + [placement]
    let n = input.count
    let origins = frames.map { $0.depth.camera.position }
    let features = frames.map(SpinRegistration.features)
    let axes = frames.map { $0.depth.camera.rotateRay([0, 0, -1]) }
    var links = [Link]()
    var rejected = Set<Int>()
    var starts = [0]
    for f in features { starts.append(starts.last! + f.count) }
    var parent = Array(0..<starts.last!)
    func root(_ i: Int) -> Int {
      var k = i
      while parent[k] != k { k = parent[k] }
      return k
    }
    for i in input.indices where features[i].count >= 24 {
      // Include repeated headings across the seam, even after a long gap.
      let choices = ((i + 1)...n).filter {
        features[$0].count >= 24 && dot(axes[i], axes[$0]) > 0.4
      }
      let byAngle = choices.sorted { dot(axes[i], axes[$0]) > dot(axes[i], axes[$1]) }
      for j in choices where j == n || j <= i + 3 || byAngle.prefix(3).contains(j) {
        guard frames[i].picture.luma != frames[j].picture.luma else { continue }
        var link = Link(a: i, b: j, matches: [])
        var conflict = false
        for (u, a) in features[i].enumerated() {
          guard let v = SpinRegistration.match(a, in: features[j]),
            SpinRegistration.match(features[j][v], in: features[i]) == u
          else { continue }
          let b = features[j][v]
          if SpinRegistration.length(a.point - b.point) > a.error + b.error { conflict = true }
          link.matches.append((u, v))
        }
        guard link.matches.count >= 24 else { continue }
        if conflict {
          rejected.insert(i)
          if j != n { rejected.insert(j) }
          continue
        }
        for (u, v) in link.matches {
          let x = root(starts[i] + u)
          let y = root(starts[j] + v)
          parent[max(x, y)] = min(x, y)
        }
        links.append(link)
      }
    }
    // Split on connected track, never on pair or frame. No test feature
    // may also constrain a fitted point, including through a loop.
    var tracks = [Int: [(Int, Int)]]()
    for i in frames.indices where !rejected.contains(i) {
      for u in features[i].indices {
        let id = root(starts[i] + u)
        if id.isMultiple(of: 3) { tracks[id, default: []].append((i, u)) }
      }
    }
    let active = tracks.keys.sorted().compactMap { id -> [(Int, Int)]? in
      let observations = tracks[id]!
      guard observations.count >= 2, Set(observations.map { $0.0 }).count == observations.count
      else { return nil }
      return observations
    }
    var fit = [Correction](repeating: Correction(), count: n + 1)
    // Block-coordinate least squares. Solve shared points then the small
    // xyz/yaw correction around each camera with adjacent AR displacement
    // priors (1 cm/axis and 0.2 degrees per half second, design assumptions).
    func point(_ i: Int, _ u: Int) -> World {
      fit[i].apply(features[i][u].point, origins[i])
    }
    for _ in 0..<8 {
      var rhs = [World](repeating: .zero, count: n)
      var w = [Double](repeating: 0, count: n)
      var torque = w
      var moment = w
      for track in active {
        var centre = World.zero
        var total = 0.0
        for (i, u) in track {
          let e = features[i][u].error
          let weight = 4 / (e * e)
          total += weight
          centre += point(i, u) * weight
        }
        centre /= total
        for (i, u) in track where i < n {
          let f = features[i][u]
          let weight = 4 / (f.error * f.error)
          let residual = centre - point(i, u)
          let v = point(i, u) - origins[i] - fit[i].offset
          let derivative = World(v.z, 0, -v.x)
          rhs[i] += residual * weight
          w[i] += weight
          torque[i] += dot(derivative, residual) * weight
          moment[i] += dot(derivative, derivative) * weight
        }
      }
      for i in 0..<n where w[i] > 0 {
        for j in [i - 1, i + 1] where j >= 0 {
          let dt = max(1, abs(frames[j].depth.time - frames[i].depth.time) / 0.5)
          let wp = 1 / (0.01 * 0.01 * dt)
          let wr = 1 / (pow(Double.pi / 900, 2) * dt)
          rhs[i] += (fit[j].offset - fit[i].offset) * wp
          w[i] += wp
          torque[i] += (fit[j].yaw - fit[i].yaw) * wr
          moment[i] += wr
        }
        fit[i].offset += 0.5 * rhs[i] / w[i]
        fit[i].yaw += 0.5 * torque[i] / moment[i]
      }
    }
    // No prior covariance is a certificate. Validate held-out depth points
    // in both pictures. Add link envelopes along paths, never divide shared
    // error by sample count. Evaluate the same rigid correction separately
    // over the entire capture and over just the launch cells.
    var edges = [(Int, Int, Double, Double)]()
    var low = pad
    var high = pad
    func include(_ p: World) {
      for k in 0..<3 {
        low[k] = min(low[k], p[k])
        high[k] = max(high[k], p[k])
      }
    }
    for i in frames.indices {
      let depth = frames[i].depth
      include(origins[i] + fit[i].offset)
      for k in depth.metres.indices {
        if let p = depth.sample(k) { include(fit[i].apply(p, origins[i])) }
      }
    }
    func corners(_ a: World, _ b: World) -> [World] {
      (0..<8).map { i in
        World(i & 1 == 0 ? a.x : b.x, i & 2 == 0 ? a.y : b.y, i & 4 == 0 ? a.z : b.z)
      }
    }
    let shaft = corners(pad - World(0.45, 0.31, 0.45), pad + World(0.45, 1.63, 0.45))
    let full = corners(low, high) + shaft
    for link in links {
      let i = link.a
      let j = link.b
      var cells = Set<Int>()
      var other = Set<Int>()
      var points = [World]()
      var squared = 0.0
      for (u, v) in link.matches where !root(starts[i] + u).isMultiple(of: 3) {
        let a = features[i][u]
        let b = features[j][v]
        let p = point(i, u)
        let q = point(j, v)
        let residual = SpinRegistration.length(p - q)
        if residual > a.error + b.error {
          rejected.insert(i)
          if j != n { rejected.insert(j) }
        }
        squared += pow(residual + a.error + b.error, 2)
        cells.insert(a.cell)
        other.insert(b.cell)
        points.append(p)
      }
      guard cells.count >= 5, other.count >= 5, points.count >= 24 else { continue }
      if let error = SpinRegistration.envelope(points, squared: squared, endpoints: full),
        let local = SpinRegistration.envelope(points, squared: squared, endpoints: shaft)
      {
        edges.append((i, j, error, local))
      }
    }
    var bound = [Double](repeating: .infinity, count: n + 1)
    bound[n] = 0
    var local = bound
    for _ in 0..<n {
      for (i, j, error, air) in edges where !rejected.contains(i) && !rejected.contains(j) {
        bound[i] = min(bound[i], bound[j] + error)
        bound[j] = min(bound[j], bound[i] + error)
        local[i] = min(local[i], local[j] + air)
        local[j] = min(local[j], local[i] + air)
      }
    }
    for i in input.indices where bound[i] <= 2 {
      out[i].depth.camera = fit[i].pose(input[i].depth.camera)
      out[i].depth.positionBound = bound[i]
      out[i].depth.launchBound = local[i]
    }
    return out
  }
}
