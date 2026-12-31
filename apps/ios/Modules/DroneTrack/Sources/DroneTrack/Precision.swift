import DroneKit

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
