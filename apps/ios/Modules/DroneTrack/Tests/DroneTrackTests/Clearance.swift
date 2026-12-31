import DroneKit
import Testing

@testable import DroneTrack

@Test func broadRegistrationCannotClearTheShaftOrSaveAFrame() {
  let p = Room.pose()
  let coarse = PoseEstimate(
    time: 1, state: .locked, body: p, camera: p, velocity: .zero, error: 0.4, confidence: 0.9)
  var transit = coarse
  transit.restrictCapture(phase: .flying)
  #expect(transit.usableLock && transit.camera == nil)
  #expect(!transit.preciseCameraLock())
  #expect(transit.motionLimit(age: 0, clearance: 0.30, travel: 1, braking: 1, cap: 1, wind: 0) == 0)
  #expect(transit.motionLimit(age: 0, clearance: 10, travel: 1, braking: 1, cap: 1, wind: 0) > 0)
  for phase in [Telemetry.Flight.grounded, .takingOff, .landing] {
    var q = coarse
    q.restrictCapture(phase: phase)
    #expect(!q.usableLock && q.camera == nil)
  }
  var q = coarse
  q.error = 0.1
  #expect(!q.preciseCameraLock())
  q.error = 0.09
  #expect(q.preciseCameraLock() && !q.preciseCameraLock(age: 0.3))
  q.source = .gps
  #expect(!q.preciseCameraLock())
}
