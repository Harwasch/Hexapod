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

  static func register(
    _ input: [Frame], placement: Frame, pad: World, calibration: Calibration? = nil
  ) -> [Frame] {
    var out = input
    for i in out.indices {
      out[i].depth.positionBound = nil
      out[i].depth.launchBound = nil
    }
    guard !input.isEmpty, input.count <= 120, placement.depth.usable,
      input.last!.depth.time < placement.depth.time,
      zip(input, input.dropFirst()).allSatisfy({ $0.depth.time < $1.depth.time })
    else { return out }
    let native = placement.picture.width >= 1280
    if native && (input.count < 6 || calibration == nil) { return out }
    func withheld(_ i: Int) -> Bool { native && i < input.count && i % 5 == 4 }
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
        if withheld(i) || withheld(j) {
          links.append(link)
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
    if native {
      guard let calibration, rejected.isEmpty else { return out }
      var validation = links
      for k in validation.indices {
        let i = validation[k].a
        let j = validation[k].b
        validation[k].matches.removeAll { u, v in
          (!withheld(i) && root(starts[i] + u).isMultiple(of: 3))
            || (!withheld(j) && root(starts[j] + v).isMultiple(of: 3))
        }
      }
      return covariance(out, frames, features, active, validation, pad, calibration)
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

extension SpinFit {
  /// Maximum fractional errors, never divided by the number of observations.
  /// No phone calibration is supplied implicitly.
  struct Calibration {
    let scale, focal, range: Double
    var report: ((Int, [Double]) -> Void)? = nil
  }

  // Solve for xyz and yaw around each optical centre. Eliminate each shared
  // landmark exactly. Isotropic point noise upper-bounds each principal
  // variance by the sum of depth and image variances. All units are SI.
  private static func covariance(
    _ input: [Frame], _ frames: [Frame], _ features: [[Feature]], _ tracks: [[(Int, Int)]],
    _ checks: [Link], _ pad: World, _ model: Calibration
  ) -> [Frame] {
    let n = input.count
    let m = 4 * n
    guard [model.scale, model.range, model.focal].allSatisfy({ (0...0.1).contains($0) }),
      frames.allSatisfy({
        !$0.depth.pictureOnly && $0.picture.width >= 1280 && $0.depth.relativeError > 0
      }),
      tracks.count >= 24
    else { return input }
    func held(_ i: Int) -> Bool { i < n && i % 5 == 4 }
    let origins = frames.map { $0.depth.camera.position }
    var info = [Double](repeating: 0, count: m * m)
    var rhs = [Double](repeating: 0, count: m)
    var support = [Int](repeating: 0, count: n + 1)
    for track in tracks {
      var sum = World.zero
      var total = 0.0
      var rows = [(Int, Double, World, [World])]()
      for (i, u) in track {
        let p = features[i][u].point
        let v = p - origins[i]
        let f = frames[i].picture
        let pixel = 0.5 / min(Double(f.width) * f.lens.fx, Double(f.height) * f.lens.fy)
        let variance = dot(v, v) * (pow(frames[i].depth.relativeError, 2) + 2 * pixel * pixel)
        guard variance > 0, variance.isFinite else { return input }
        let weight = 1 / variance
        total += weight
        sum += weight * p
        support[i] += 1
        if i != n {
          rows.append((4 * i, weight, p, [[1, 0, 0], [0, 1, 0], [0, 0, 1], [v.z, 0, -v.x]]))
        }
      }
      let mean = sum / total
      for (i, w, p, a) in rows {
        for r in 0..<4 {
          rhs[i + r] += w * dot(a[r], mean - p)
          for (j, b, _, c) in rows {
            let factor = w * ((i == j ? 1 : 0) - b / total)
            for s in 0..<4 { info[(i + r) * m + j + s] += factor * dot(a[r], c[s]) }
          }
        }
      }
    }
    guard support[n] >= 24 else { return input }
    // Skip even the AR observations of validation cameras. Bridge those
    // times at their full interval. Unused variables have identity blocks.
    for i in 0..<n {
      if held(i) {
        for k in 0..<4 { info[(4 * i + k) * (m + 1)] = 1 }
        continue
      }
      let j = held(i + 1) ? i + 2 : i + 1
      let dt = max(1, (frames[j].depth.time - frames[i].depth.time) / 0.5)
      for k in 0..<4 {
        let a = 4 * i + k
        let b = 4 * j + k
        let w = 1 / (dt * pow(k == 3 ? Double.pi / 900 : 0.01, 2))
        info[a * m + a] += w
        if j != n {
          info[b * m + b] += w
          info[a * m + b] -= w
          info[b * m + a] -= w
        }
      }
    }
    // Cholesky. No diagonal rescue of a singular fit.
    for i in 0..<m {
      for j in 0...i {
        var x = info[i * m + j]
        for k in 0..<j { x -= info[i * m + k] * info[j * m + k] }
        if i == j {
          guard x > 0 && x.isFinite else { return input }
          info[i * m + i] = sqrt(x)
        } else {
          info[i * m + j] = x / info[j * m + j]
        }
      }
    }
    func forward(_ b: [Double]) -> [Double] {
      var x = b
      for i in 0..<m {
        for j in 0..<i { x[i] -= info[i * m + j] * x[j] }
        x[i] /= info[i * m + i]
      }
      return x
    }
    var solution = forward(rhs)
    for i in (0..<m).reversed() {
      for j in (i + 1)..<m { solution[i] -= info[j * m + i] * solution[j] }
      solution[i] /= info[i * m + i]
    }
    var poses = [Correction](repeating: Correction(), count: n + 1)
    for i in 0..<n where !held(i) {
      let j = i * 4
      poses[i] = Correction(
        offset: World(solution[j], solution[j + 1], solution[j + 2]), yaw: solution[j + 3])
      guard abs(poses[i].yaw) <= 0.04 else { return input }
    }
    // Withheld exposures use the uncorrected AR pose. Never publish them.
    // A validation point can neither train a landmark nor join two training tracks.
    var neighbours = [[Int]](repeating: [], count: n + 1)
    var discrepancy = 0.0
    for link in checks where link.matches.count >= 24 {
      let i = link.a
      let j = link.b
      var left = Set<Int>()
      var right = Set<Int>()
      var mean = World.zero
      for (u, v) in link.matches {
        let a = features[i][u]
        let b = features[j][v]
        left.insert(a.cell)
        right.insert(b.cell)
        let residual = poses[i].apply(a.point, origins[i]) - poses[j].apply(b.point, origins[j])
        guard SpinRegistration.length(residual) <= a.error + b.error else { return input }
        mean += residual
      }
      guard left.count >= 5, right.count >= 5 else { continue }
      discrepancy = max(discrepancy, SpinRegistration.length(mean) / Double(link.matches.count))
      neighbours[i].append(j)
      neighbours[j].append(i)
    }
    var seen: Set<Int> = [n]
    var queue = [n]
    while let i = queue.popLast() {
      for j in neighbours[i] where seen.insert(j).inserted { queue.append(j) }
    }
    guard seen.contains(where: held) else { return input }
    var out = input
    for i in input.indices where !held(i) && support[i] >= 24 && seen.contains(i) {
      // C = L^-T L^-1. Use the trace of J C J^T as an upper bound
      // to its largest eigenvalue. Retain yaw-translation covariance.
      let cols = (0..<4).map { k -> [Double] in
        var unit = [Double](repeating: 0, count: m)
        unit[i * 4 + k] = 1
        return forward(unit)
      }
      func cov(_ a: Int, _ b: Int) -> Double {
        zip(cols[a], cols[b]).reduce(0) { $0 + $1.0 * $1.1 }
      }
      let tr = cov(0, 0) + cov(1, 1) + cov(2, 2)
      let xYaw = cov(0, 3)
      let zYaw = cov(2, 3)
      let yaw = cov(3, 3)
      let camera = poses[i].pose(frames[i].depth.camera)
      var terms = [Double]()
      func bound(_ p: World, trace: Bool = false) -> Double {
        let v = p - camera.position
        let varP = tr + (v.x * v.x + v.z * v.z) * yaw + 2 * (v.z * xYaw - v.x * zYaw)
        let statistical = 3.7 * sqrt(max(0, varP))  // 99% 4-DOF ellipsoid under Gaussian model
        let linearization = 0.5 * poses[i].yaw * poses[i].yaw * SpinRegistration.length(v)
        let scale = model.scale * SpinRegistration.length(p - pad)
        let lever = SpinRegistration.length(v) + SpinRegistration.length(pad - origins[n])
        let focal = lever * model.focal / (1 - model.focal)
        let bias = lever * model.range / (1 - model.focal)
        let total = max(statistical, discrepancy) + linearization + scale + focal + bias
        if trace && total > (terms.last ?? 0) {
          terms = [statistical, discrepancy, linearization, scale, focal, bias, total]
        }
        return total
      }
      var local = 0.0
      for x in [-1.0, 1] {
        for y in [-1.0, 2.32] {
          for z in [-1.0, 1] {
            local = max(local, bound(pad + World(x, y, z), trace: true))
          }
        }
      }
      var full = max(local, bound(camera.position))
      var d = frames[i].depth
      d.camera = camera
      for k in d.metres.indices {
        if let p = d.sample(k) { full = max(full, bound(p)) }
      }
      guard full.isFinite, full <= 2 else { continue }
      d.positionBound = full
      d.launchBound = local
      model.report?(i, terms)
      out[i].depth = d
    }
    return out
  }
}
