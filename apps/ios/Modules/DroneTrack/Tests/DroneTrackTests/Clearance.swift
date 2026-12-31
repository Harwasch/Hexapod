import DroneKit
import DroneSimulated
import Foundation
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

@Test func broadSurveyUsesMotionAndPicturesTogether() async throws {
  try await surveyPrefix(DroneTracker())
}

private func surveyPrefix(_ tracker: isolated DroneTracker) throws {
  let world = try SimulatedWorld(site: .property, seed: 2).launching(at: [20, 32.5])
  var spin = ninthSpin(world)
  spin.keyframes.removeAll { $0.depth.positionBound == 0.06 }
  try tracker.begin(scan: spin, profile: SimulatedWorld.profile)
  // Ascend vertically, turn west, traverse grass, then cut the video.
  func ramp(_ u: Double) -> Double {
    let x = max(0, min(1, u))
    return x * x * (3 - 2 * x)
  }
  func body(_ t: Double) -> XYZ {
    world.launch.position + XYZ(-5 * ramp((t - 5) / 5), 2 * ramp((t - 0.5) / 2.5), 0)
  }
  var wide = 0
  var initial = 0
  var previous = 0.0
  var readings = AircraftReadings(world: world)
  for i in 0..<108 {
    let t = Double(i) / 10
    let heading = -Double.pi / 2 * ramp((t - 3) / 2)
    let pitch = -0.65 * ramp((t - 4) / 2)
    let pose = SimulatedWorld.pose(at: body(t), yaw: heading, pitch: pitch)
    var f = world.render(camera: pose, time: t + 0.08, rgb: false).picture
    if i >= 101 { f.luma = Array(repeating: 15, count: f.luma.count) }
    let v = (body(t + 0.005) - body(t - 0.005)) / 0.01
    let local = XYZ(v.x * cos(heading), v.y, -v.x * sin(heading))
    let packet = Telemetry(
      receivedAt: t, flight: i < 5 ? .grounded : .flying, motorsOn: i >= 5,
      height: pose.position.y - world.launch.position.y, velocity: local,
      attitude: [0, heading, 0],
      gimbalPitch: pitch, sourceOrder: UInt64(i))
    let info = readings.sample(packet, clip: &f)
    let fix = tracker.track(f, telemetry: info)
    let z = tracker.takeDepth()
    if i >= 101 { #expect(!fix.usableLock && z == nil) }
    if fix.usableLock {
      let radius = fix.positionBound(age: 0)
      let actual = distance(fix.body!.position - pose.position)
      #expect(actual <= radius, "frame \(i)")
      if i < 5 { initial += 1 }
      if radius >= 0.30 {
        wide += 1
        #expect(z == nil && fix.camera == nil)
      }
      if tracker.mapStats?.anchored == 0 { #expect(radius >= previous) }
      previous = radius
    }
  }
  print("Simulated survey stationary", initial, "wide", wide, "final bound", previous)
  #expect(initial > 0 && wide > 0)
}
