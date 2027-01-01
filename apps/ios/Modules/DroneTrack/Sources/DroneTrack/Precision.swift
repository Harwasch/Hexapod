import DroneKit
import Foundation

extension PoseEstimate {
  /// Narrow evidence gate, separate from structural lock and clearance.
  /// The former 0.05/sigma > 0.5 implied a strict 30 cm capture bound.
  /// Aged evidence must fit too. This check never grants motion.
  public func preciseCameraLock(age: Double = 0) -> Bool {
    usableLock && source == .camera && camera != nil && positionBound(age: age) < 0.30
  }

  /// Do not let a broad navigation pose become a saved camera or map proof.
  /// The guard may still assess horizontal transit against proved clearance.
  public mutating func restrictCapture(phase: Telemetry.Flight?) {
    guard !preciseCameraLock() else { return }
    camera = nil
    if phase == .grounded || phase == .landing || phase == .takingOff {
      state = .weak
    }
  }
}

extension PoseEstimate {
  // Keep support and sigma for diagnostics. No old transform may leak
  // through a consumer which only tests for a non-nil body or camera.
  mutating func requirePositionBound(below radius: Double) {
    guard state == .locked else { return }
    if !radius.isFinite || !(positionBound(age: 0) < radius) {
      state = .lost
      body = nil
      camera = nil
      velocity = nil
    }
  }
}

/// Only the fraction of a motion integral that moved the final pose
/// can transfer a relative packet timing error into a position fix.
struct CaptureBudget {
  let exposure, clock: Double
  init(
    velocity: SIMD3<Double>?, motionSigma: Double, derivative: Bool, packet: Bool,
    clock: Double, influence: Double
  ) {
    let speed = velocity.map { sqrt(($0 * $0).sum()) } ?? 0
    // The no-derivative fallback already covers the physical speed
    // envelope, regardless of what the packet says. Do not add that
    // envelope twice when exactly one packet happened to arrive.
    let rms = derivative ? hypot(speed, motionSigma) : max(motionSigma, speed)
    exposure = rms * 0.08 / sqrt(3)
    self.clock = packet ? speed * clock * influence : 0
  }
}
