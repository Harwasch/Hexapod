import DroneKit
import DroneSimulated
import Foundation

/// A diagnostic on the exact first and completing pictures selected by v1.
/// Rates are in 4K pixels/second. Neither filtering nor re-pairing is allowed.
final class PairBlur {
  struct Motion: Codable {
    let velocity: P
    let angular: Double

    static func rate(yaw: Double, pitch: Double, dt: Double) -> Double {
      hypot(atan2(sin(yaw), cos(yaw)), pitch) / dt
    }
  }

  struct Capture {
    private var previous: (yaw: Double, pitch: Double, time: Double)?
    private(set) var samples = [Motion]()

    mutating func tick(_ exposure: Exposure, scored: Bool) {
      let nose = exposure.body.rotate([0, 0, -1])
      let yaw = atan2(nose.x, -nose.z)
      let pitch = asin(min(1, max(-1, exposure.camera.rotate([0, 0, -1]).y)))
      if scored, let previous {
        let speed = Motion.rate(
          yaw: yaw - previous.yaw, pitch: pitch - previous.pitch,
          dt: exposure.time - previous.time)
        samples.append(Motion(velocity: exposure.velocity, angular: speed))
      }
      previous = (yaw, pitch, exposure.time)
    }
  }

  struct Count: Encodable {
    var pairs = 0, dim = 0, room = 0, daylight = 0
    mutating func record(_ worst: Double) {
      pairs += 1
      if worst < 30 { dim += 1 }
      if worst < 120 { room += 1 }
      if worst < 800 { daylight += 1 }
    }
  }
  struct Scope: Encodable {
    var surface = Count(), coarse = Count(), close = Count()
  }
  struct Report: Encodable {
    let room: Scope
    let home: Scope?
  }

  private let samples: [Motion]
  private var lateral = 0.0, angular = 0.0
  private var patches = [P: [P: Double]]()
  private var coarse = [P: Double](), close = [P: Double]()
  var roomOnly = false
  private var roomCounts = Scope(), homeCounts = Scope()
  var report: Report { Report(room: roomCounts, home: roomOnly ? nil : homeCounts) }

  init(_ samples: [Motion]) { self.samples = samples }

  func frame(_ i: Int, camera: Pose) {
    let motion = samples[i]
    lateral = motion.velocity.cross(camera.rotate([0, 0, -1])).norm
    angular = motion.angular
  }

  func pixelsPerSecond(_ opticalZ: Double) -> Double {
    3840 * SimulatedWorld.lens.fx * (lateral / opticalZ + angular)
  }

  func surface(_ patch: Surface.Patch, depth: Double, room: Bool) {
    let rate = pixelsPerSecond(depth)
    if patch.first == nil {
      patches[patch.centre, default: [:]][patch.normal] = rate
    } else if let first = patches[patch.centre]?[patch.normal] {
      let worst = max(first, rate)
      homeCounts.surface.record(worst)
      if room { roomCounts.surface.record(worst) }
    }
  }

  func horizontal(
    _ cell: Footprint.Cell, depth: Double, detailed: Bool, room: Bool,
    wide: Bool, fine: Bool
  ) {
    let rate = pixelsPerSecond(depth)
    if detailed {
      if cell.close == nil {
        close[cell.p] = rate
        return
      }
      let worst = max(close[cell.p]!, rate)
      if fine {
        homeCounts.close.record(worst)
        if room { roomCounts.close.record(worst) }
      }
      // A qualifying close pair can also earn coarse if its original ray failed.
      if !cell.counted && wide {
        homeCounts.coarse.record(worst)
        if room { roomCounts.coarse.record(worst) }
      }
    } else if cell.coarse == nil {
      coarse[cell.p] = rate
    } else if wide {
      let worst = max(coarse[cell.p]!, rate)
      homeCounts.coarse.record(worst)
      if room { roomCounts.coarse.record(worst) }
    }
  }
}
