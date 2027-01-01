import Capture
import DroneKit
import DroneTrack
import Foundation
import LiveSplat

enum SpinPictures {
  typealias Frame = SpinScan.Keyframe

  /// Keep only measured stereo sites. Neither a failed match nor a
  /// background seen through a conflicting foreground is evidence of air.
  static func measure(_ input: [Frame]) -> [Frame] {
    let window = PhoneStereo()
    var frames = input
    for i in frames.indices {
      let f = input[i]
      guard var stereo = window.read(f.picture, camera: f.depth.camera) else { continue }
      stereo.pictureOnly = true
      if f.depth.pictureOnly {
        frames[i].depth = stereo
      } else {
        check(&frames[i].depth, against: stereo)
      }
    }
    return frames
  }

  static func check(_ d: inout DepthView, against other: DepthView) {
    guard d.usable, other.usable, d.camera == other.camera, d.lens == other.lens,
      d.time == other.time
    else { return }
    d.warnings += other.warnings
    for i in d.metres.indices {
      let x = i % d.width
      let y = i / d.width
      let j =
        ((2 * y + 1) * other.height / (2 * d.height)) * other.width + (2 * x + 1) * other.width
        / (2 * d.width)
      let a = Double(d.metres[i])
      let b = Double(other.metres[j])
      guard a > 0, b > 0, a.isFinite, b.isFinite,
        abs(a - b) > 2 * (a * d.relativeError + b * other.relativeError)
      else { continue }
      let u = ((Double(x) + 0.5) / Double(d.width) - d.lens.cx) / d.lens.fx
      let v = (d.lens.cy - (Double(y) + 0.5) / Double(d.height)) / d.lens.fy
      d.warnings.append(World(u, v, -1) * min(a, b))
      d.metres[i] = .nan
    }
  }

  /// Worst scale mismatch, in one interval for the entire scan.
  /// Do not average over the silhouette or substitute the padded hull.
  static func scale(profile: DroneProfile, widths: [Double], error: Double) -> Double? {
    guard let width = profile.outlineWidth, let tolerance = profile.outlineTolerance,
      width.isFinite, width > 0, tolerance >= 0, tolerance < width, error >= 0, error.isFinite,
      widths.count >= 9
    else { return nil }
    var worst = 0.0
    for w in widths {
      guard w.isFinite, w > error, abs(w - width) <= error + tolerance else { return nil }
      worst = max(worst, (abs(w - width) + error + tolerance) / (w - error))
    }
    return worst
  }

  /// Require a complete, isolated foreground component with floor visible
  /// beyond both extremities on every cross-section. A cropped or missing
  /// edge, holes or a high occluder make the check unavailable.
  static func outline(_ d: DepthView, launch: Pose, profile: DroneProfile) -> Double? {
    guard d.usable, let width = profile.outlineWidth, width > 0, width.isFinite,
      profile.outlineTolerance != nil, d.camera.rotateRay([0, 0, -1]).y < -0.9
    else { return nil }
    let right = launch.rotateRay([1, 0, 0])
    let floor = launch.position.y - profile.halfExtents.y
    var rows = [Int: [(Int, Double)]]()
    var error = 0.0
    for i in d.metres.indices {
      guard let p = d.sample(i) else { continue }
      let delta = p - launch.position
      guard abs(delta.x) < width, abs(delta.z) < width else { continue }
      let z = Double(d.metres[i])
      let e = 2 * d.relativeError * z
      guard p.y + e <= floor + 2 * profile.halfExtents.y else { return nil }
      if p.y - e <= floor { continue }
      error = max(error, 2 * z / (Double(d.width) * d.lens.fx) + 2 * e)
      rows[i / d.width, default: []].append((i, dot(delta, right)))
    }
    let indices = rows.keys.sorted()
    guard let first = indices.first, let last = indices.last, last - first + 1 == rows.count else {
      return nil
    }
    var widths = [Double]()
    for row in indices {
      guard let samples = rows[row], let a = samples.first, let b = samples.last,
        b.0 - a.0 + 1 == samples.count, a.0 % d.width > 0, b.0 % d.width < d.width - 1,
        let left = d.sample(a.0 - 1), let right = d.sample(b.0 + 1),
        abs(left.y - floor) < 0.04, abs(right.y - floor) < 0.04
      else { return nil }
      widths.append(abs(b.1 - a.1))
    }
    return scale(profile: profile, widths: widths, error: error)
  }

  static func registered(
    _ input: [Frame], placement: Frame, launch: Pose, profile: DroneProfile?,
    calibration: SpinFit.Calibration? = nil
  )
    -> [Frame]
  {
    var result = SpinFit.register(
      input, placement: placement, pad: launch.position, calibration: calibration)
    let scaleError = profile.flatMap { outline(placement.depth, launch: launch, profile: $0) }
    for i in result.indices where result[i].depth.pictureOnly || placement.depth.pictureOnly {
      var d = result[i].depth
      if let error = scaleError, let bound = d.positionBound {
        var radius = SpinRegistration.length(d.camera.position - launch.position)
        for j in d.metres.indices {
          if let p = d.sample(j) {
            radius = max(radius, SpinRegistration.length(p - launch.position))
          }
        }
        d.positionBound = bound + error * radius
        d.launchBound = d.launchBound.map { $0 + error * 1.76 }
      } else {
        d.positionBound = nil
        d.launchBound = nil
      }
      result[i].depth = d
    }
    return result
  }

  // Only adjacent measured sites form triangles. No extrusion of wall
  // planes, hole filling, or inferred mesh faces across discontinuities.
  static func surface(_ frames: [Frame]) throws -> ScanMesh {
    var mesh = ScanMesh()
    for frame in frames {
      let d = frame.depth
      guard d.usable else { throw CaptureError.invalidFrame }
      var indices = Array(repeating: UInt32.max, count: d.metres.count)
      for i in d.metres.indices {
        guard let p = d.sample(i) else { continue }
        guard mesh.vertices.count < 2_000_000 else { throw CaptureError.invalidFile }
        indices[i] = UInt32(mesh.vertices.count)
        mesh.vertices.append(SIMD3<Float>(p))
        guard i >= d.width, i % d.width != 0 else { continue }
        for (a, b) in [(i - d.width - 1, i - 1), (i - d.width, i - d.width - 1)] {
          guard indices[a] != .max, indices[b] != .max else { continue }
          let z = SIMD3(d.metres[a], d.metres[b], d.metres[i])
          guard z.max() - z.min() < 0.12 else { continue }
          mesh.faces.append(.init([indices[a], indices[b], indices[i]], classification: 0))
        }
      }
    }
    guard !mesh.faces.isEmpty else { throw CaptureError.incomplete }
    return mesh
  }
}
