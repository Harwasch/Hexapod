import DroneKit
import Foundation

/// Register LiDAR frames directly to the picture in which the pad was placed.
/// No chain of small pairwise residuals, no accuracy inferred from AR tracking state.
struct SpinRegistration {
  struct Feature {
    let index: Int
    let bits: UInt64
    let context: UInt64
    let cell: Int
    let point: World
    let error: Double
  }

  private let reference: [Feature]
  private let placement: SpinScan.Keyframe

  init(_ placement: SpinScan.Keyframe) {
    self.placement = placement
    reference = Self.features(placement)
  }

  static func length(_ p: World) -> Double { sqrt(dot(p, p)) }

  // One local contrast peak per block. Match appearance *before* comparing
  // poses so a slipped pose cannot choose its own corroborating observation.
  static func features(_ frame: SpinScan.Keyframe) -> [Feature] {
    let f = frame.picture
    let d = frame.depth
    let w = f.width
    let h = f.height
    guard f.usable, d.usable, f.time == d.time,
      f.lens == d.lens, f.lens.calibrated, d.relativeError > 0, w >= 16, h >= 16,
      w * h <= 1920 * 1440
    else { return [] }
    let pixel = hypot(1 / (Double(d.width) * d.lens.fx), 1 / (Double(d.height) * d.lens.fy))
    let step = max(4, (max(w, h) + 47) / 48)
    var result = [Feature]()
    for y in stride(from: 3, to: h - 3, by: step) {
      for x in stride(from: 3, to: w - 3, by: step) {
        var best = 0
        var index = 0
        for v in y..<min(y + step, h - 3) {
          for u in x..<min(x + step, w - 3) {
            let i = v * w + u
            let a = Int(f.luma[i + 1]) - Int(f.luma[i - 1])
            let b = Int(f.luma[i + w]) - Int(f.luma[i - w])
            let score = min(abs(a), abs(b))
            if score > best {
              best = score
              index = i
            }
          }
        }
        let di =
          (2 * (index / w) + 1) * d.height / (2 * h) * d.width
          + (2 * (index % w) + 1) * d.width / (2 * w)
        guard best > 0, var point = d.sample(di) else { continue }
        if w >= 1280 {
          // Project on the measured optical feature ray, not the centre of
          // its much larger depth pixel. Refuse unresolved discontinuities.
          let z = Double(d.metres[di])
          guard di % d.width > 0, di % d.width + 1 < d.width, di >= d.width,
            di + d.width < d.metres.count,
            [di - 1, di + 1, di - d.width, di + d.width].allSatisfy({
              abs(Double(d.metres[$0]) - z) <= 2 * d.relativeError * z
            })
          else { continue }
          let uv =
            (PlanPoint(Double(index % w), Double(index / w)) + 0.5)
            / PlanPoint(Double(w), Double(h))
          point = d.camera.position + z * d.ray(uv)
        }
        var sum = 0
        var squares = 0
        for v in -3...3 {
          for u in -3...3 {
            let value = Int(f.luma[index + v * w + u])
            sum += value
            squares += value * value
          }
        }
        // Same minimum patch energy as the tracker pad check.
        guard squares - sum * sum / 49 >= 1600 else { continue }
        var bits: UInt64 = 0
        for v in -3...3 {
          for u in -3...3 {
            bits = (bits << 1) | (49 * Int(f.luma[index + v * w + u]) > sum ? 1 : 0)
          }
        }
        var context: UInt64 = 0
        if w >= 1280 {
          let x = index % w
          let y = index / w
          guard x >= 15, x + 15 < w, y >= 15, y + 15 < h else { continue }
          for v in -3...3 {
            for u in -3...3 {
              context = (context << 1) | (49 * Int(f.luma[index + (v * w + u) * 5]) > sum ? 1 : 0)
            }
          }
        }
        let z = Double(d.metres[di])
        // Two sigma along the measured ray plus a full pixel diagonal
        // at the upper end of that interval, in each camera separately.
        let fraction = 2 * d.relativeError
        let error = fraction * length(point - d.camera.position) + pixel * z * (1 + fraction)
        let cell = 4 * (3 * (index / w) / h) + 4 * (index % w) / w
        result.append(
          Feature(
            index: index, bits: bits, context: context, cell: cell, point: point, error: error))
      }
    }
    return result
  }

  static func match(_ feature: Feature, in choices: [Feature]) -> Int? {
    var first = 50
    var second = 50
    var index = 0
    for i in choices.indices {
      let distance =
        (feature.bits ^ choices[i].bits).nonzeroBitCount
        + (feature.context ^ choices[i].context).nonzeroBitCount
      if distance < first {
        second = first
        first = distance
        index = i
      } else {
        second = min(distance, second)
      }
    }
    // At most four of 49 signs differ. Require a distinct runner-up.
    return first <= 4 && second >= first + 5 ? index : nil
  }

  func bound(for frame: SpinScan.Keyframe) -> Double? {
    guard reference.count >= 24, frame.picture.time < placement.picture.time,
      frame.picture.luma != placement.picture.luma
    else { return nil }
    let features = Self.features(frame)
    var points = [World]()
    var cells = Set<Int>()
    var otherCells = Set<Int>()
    var squared = 0.0
    for (i, a) in features.enumerated() {
      guard let j = Self.match(a, in: reference), Self.match(reference[j], in: features) == i
      else { continue }
      let b = reference[j]
      let residual = Self.length(a.point - b.point)
      let error = a.error + b.error
      // A confident contradiction vetoes the frame, even in a minority region.
      guard residual <= error else { return nil }
      squared += (residual + error) * (residual + error)
      points.append(a.point)
      cells.insert(a.cell)
      otherCells.insert(b.cell)
    }
    guard points.count >= 24, cells.count >= 5, otherCells.count >= 5 else { return nil }
    let d = frame.depth
    var endpoints = [d.camera.position]
    for i in d.metres.indices {
      if let point = d.sample(i) { endpoints.append(point) }
    }
    return Self.envelope(points, squared: squared, endpoints: endpoints)
  }

  static func envelope(_ points: [World], squared: Double, endpoints: [World]) -> Double? {
    let n = Double(points.count)
    let centre = points.reduce(World.zero, +) / n
    var diagonal = World.zero
    var off = World.zero
    for point in points {
      let v = point - centre
      diagonal += v * v
      off += v * World(v.y, v.z, v.x)
    }
    // Minimum mean squared distance to any rotation axis through the
    // centroid is the sum of the two smaller covariance eigenvalues.
    // Sum of principal minors / trace is a lower bound on that sum.
    let minors = dot(diagonal, World(diagonal.y, diagonal.z, diagonal.x)) - dot(off, off)
    let spread = minors / (diagonal.sum() * n)
    guard spread > 0 else { return nil }

    // For a rigid correction, mean squared displacement is centroid
    // displacement squared + rotation chord squared times axis spread.
    // Cauchy-Schwarz bounds displacement at every ray origin and endpoint.
    // Shared errors never shrink as 1/sqrt(count).
    var radius = 0.0
    for point in endpoints { radius = max(radius, length(point - centre)) }
    let bound = sqrt(squared / n * (1 + radius * radius / spread))
    return (0...2).contains(bound) ? bound : nil
  }
}
