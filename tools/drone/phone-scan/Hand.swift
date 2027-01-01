import DroneKit
import Foundation

@testable import DroneSimulated
@testable import DroneSupport

// Virtual clearance trial only. Camera axis up. Sweep a shallow helix
// with a flat phone so the broad face moves perpendicular to its plane.
enum Pass {
  static let half = SIMD3<Double>(0.075, 0.004, 0.035)
  static func pose(_ p: SIMD3<Double>, _ t: Double) -> Pose {
    let phase = 2 * Double.pi * t / 3
    let r = 0.20 * min(1, t / 1.5)
    let xyz = SIMD3(r * cos(phase), 0.008 + 1.32 * t / 15, r * sin(phase))
    return SimulatedWorld.pose(at: p + xyz, yaw: 0, pitch: .pi / 2)
  }
  static func report(_ w: SimulatedWorld, _ t: Double) -> Pose {
    let pad = w.launch.position
    var q = w.phonePose(pose(pad, t), time: t)
    let start = pose(pad, 0)
    let offset = w.phonePose(start, time: 0).position - start.position
    q.position -= offset
    let sign = w.seed.isMultiple(of: 2) ? 1.0 : -1.0
    q.position += (q.position - pad) * (0.02 * sign)
    return q
  }
  static func error(_ t: Double) -> Double {
    // Physical start reference at pad. Horizontal bias at t=0 cancels,
    // vertical component may reverse. Include scale and yaw of phone corners.
    let slip = hypot(0.0007 * t, 0.3 * (0.006 + 0.0007 * t))
    let scale = 0.02 * hypot(0.20, 0.008 + 1.32 * t / 15)
    return slip * 1.02 + scale + 0.085 * (0.0008 + 0.00012 * t)
  }

  static func images(_ site: Site, until stop: Double = 15) -> [SpinScan.Keyframe] {
    var result = [SpinScan.Keyframe]()
    for i in 0...30 {
      let t = Double(i) / 2
      if t >= stop && stop < 15 { break }
      var f = site.phoneView(pose(site.world.launch.position, t), time: t)
      f.depth.camera = report(site.world, t)
      f.depth.positionBound = nil
      f.depth.relativeError = 0.02
      f.depth.metres = f.depth.metres.map { $0 >= 0.15 ? $0 : .nan }
      result.append(f)
    }
    return result
  }

  struct Objection {
    let point: SIMD3<Double>
    let error: Double
    let time: Double
  }

  static func objections(
    _ input: [SpinScan.Keyframe], pad: SIMD3<Double>, side: Double, top: Double, pictures: Bool
  ) -> [Objection] {
    var frames = input
    if pictures {
      for i in frames.indices {
        frames[i].depth.pictureOnly = true
        frames[i].depth.metres = frames[i].depth.metres.map { _ in .nan }
      }
    }
    var objects = [Objection]()
    for f in SpinPictures.measure(frames) {
      let d = f.depth
      func veto(_ p: SIMD3<Double>) {
        let v = p - pad
        let e =
          error(d.time) + SpinRegistration.length(p - d.camera.position)
          * (2 * d.relativeError + 0.003)
        // A veto only, including ambiguous returns near the boundary.
        if abs(v.x) <= side + e && abs(v.z) <= side + e && v.y + e >= 0 && v.y - e <= top {
          objects.append(.init(point: p, error: e, time: d.time))
        }
      }
      for i in d.metres.indices {
        if let p = d.sample(i) { veto(p) }
      }
      for ray in d.warnings { veto(d.camera.position + d.camera.rotateRay(ray)) }
    }
    return objects
  }
}
