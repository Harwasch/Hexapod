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
  // Retrace the path after a seven-picture interruption. Reacquire
  // against the measured scan before reporting grounded again.
  func body(_ time: Double) -> XYZ {
    let t = min(time, 21 - time)
    return world.launch.position + XYZ(-5 * ramp((t - 5) / 5), 2 * ramp((t - 0.5) / 2.5), 0)
  }
  var wide = 0
  var initial = 0
  var previous = 0.0
  var readings = AircraftReadings(world: world)
  var resumed = false
  var home = false
  var keys = 0
  for i in 0..<211 {
    let t = Double(i) / 10
    let u = min(t, 21 - t)
    let heading = -Double.pi / 2 * ramp((u - 3) / 2)
    let pitch = -0.65 * ramp((u - 4) / 2)
    let pose = SimulatedWorld.pose(at: body(t), yaw: heading, pitch: pitch)
    var f = world.render(camera: pose, time: t + 0.08, rgb: false).picture
    if (101...107).contains(i) { f.luma = Array(repeating: 15, count: f.luma.count) }
    let v = (body(t + 0.005) - body(t - 0.005)) / 0.01
    let local = XYZ(v.x * cos(heading), v.y, -v.x * sin(heading))
    let packet = Telemetry(
      receivedAt: t, flight: i < 5 ? .grounded : .flying, motorsOn: i >= 5,
      height: pose.position.y - world.launch.position.y, velocity: local,
      attitude: [0, heading, 0],
      gimbalPitch: pitch, sourceOrder: UInt64(i))
    let info = readings.sample(packet, clip: &f)
    let fix = tracker.track(f, telemetry: info)
    if ProcessInfo.processInfo.environment["TRACK_DIAGNOSTICS"] != nil, let a = tracker.mapStats {
      print(
        "grass", i, fix.state.rawValue, fix.error, fix.confidence, a.anchored, a.metric, a.bearings,
        a.keyframes, a.path, tracker.audit?.place ?? -1, tracker.audit?.verified ?? -1)
    }
    let z = tracker.takeDepth()
    if (101...107).contains(i) { #expect(!fix.usableLock && z == nil) }
    if fix.usableLock {
      let radius = fix.positionBound(age: 0)
      let actual = distance(fix.body!.position - pose.position)
      #expect(actual <= radius, "frame \(i)")
      if i < 5 { initial += 1 }
      if (108...126).contains(i) { resumed = true }
      if i > 175 && tracker.mapStats?.anchored == 1 && fix.preciseCameraLock() { home = true }
      if i < 101 { keys = max(keys, Int(tracker.mapStats?.keyframes ?? 0)) }
      if radius >= 0.30 {
        wide += 1
        #expect(z == nil && fix.camera == nil)
      }
      if tracker.mapStats?.anchored == 0 { #expect(radius >= previous) }
      previous = radius
    }
  }
  print("Simulated survey stationary", initial, "wide", wide, "final bound", previous, "keys", keys)
  #expect(initial > 0 && wide > 0)
  #expect(resumed)
  #expect(home)
  #expect(keys > 0)
}

@Test func exposureUncertaintyCannotResetTheMap() async throws {
  let tracker = DroneTracker()
  let views = (0...4).map { Room.view(Room.pose(0.11 * Double($0)), Double($0) / 10) }
  try await tracker.begin(scan: Room.scan(views), profile: Room.profile)
  var loose = 0
  for (i, view) in views.enumerated() {
    let packet = Telemetry(
      receivedAt: view.picture.time, flight: .flying, height: 1.3, velocity: [1.1, 0, 0],
      attitude: .zero, gimbalPitch: 0, sourceOrder: UInt64(i))
    let pose = await tracker.track(view.picture, telemetry: packet)
    let stats = await tracker.mapStats
    let depth = await tracker.takeDepth()
    guard pose.usableLock && pose.positionBound(age: 0) >= 0.30 else { continue }
    loose += 1
    #expect(stats?.anchored == 0)
    #expect(pose.camera == nil && depth == nil)
  }
  #expect(loose > 0)
}

@Test func recoveryDoesNotRelabelTheQualityOfAnUnusableFix() {
  let pose = Room.pose()
  var fix = PoseEstimate(
    time: 366, state: .locked, body: pose, camera: pose, velocity: .zero, error: 5.52 / 3,
    confidence: 0.91)
  for limit in [0.30, 1.0, Double.nan, Double.infinity, -1] {
    var rejected = fix
    rejected.requirePositionBound(below: limit)
    #expect(rejected.state == .lost && rejected.body == nil && rejected.camera == nil)
    #expect(rejected.error == fix.error && rejected.confidence == 0.91 && !rejected.usableLock)
  }
  fix.error = 0.20
  fix.requirePositionBound(below: 1)
  #expect(fix.usableLock)
  fix.requirePositionBound(below: 0.30)
  #expect(fix.state == .lost)
}
