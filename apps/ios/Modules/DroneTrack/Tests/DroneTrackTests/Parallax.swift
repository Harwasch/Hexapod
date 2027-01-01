import DroneKit
import Foundation
import Testing

@testable import DroneTrack

// Scale the ray-cast room so the back wall is 12 metres away. Withhold
// every depth. The tracker gets only the phone poses and pictures.
private func distantScene(_ tracker: isolated DroneTracker) throws {
  var keys = [SpinScan.Keyframe]()
  for i in -4...4 {
    var key = Room.view(Room.pose(Double(i) * 0.09, y: 1.42), Double(i + 4) * 0.4)
    key.depth.camera.position *= 3
    key.depth.metres = .init(repeating: 0, count: key.depth.metres.count)
    key.depth.positionBound = 0.01
    keys.append(key)
  }
  var scan = Room.scan(keys)
  scan.launch = Room.pose(y: 3.9)
  let frame = Room.view(Room.pose(), 5).picture
  let packet = Telemetry(
    receivedAt: 5, flight: .grounded, motorsOn: false, height: 0,
    velocity: .zero, attitude: .zero, gimbalPitch: 0)
  try tracker.begin(scan: scan, profile: Room.profile)
  let s = tracker.survey
  let fix = tracker.track(frame, telemetry: packet)
  print(
    "parallax", s.lidar, s.near, s.middle, s.far, s.bearings, tracker.startCheck, fix.confidence,
    fix.error)
  #expect(s.lidar == 0 && s.middle >= 24)
  #expect(tracker.startCheck.goodEnough)
  #expect(fix.usableLock)
  if let body = fix.body {
    #expect(distance(body.position - scan.launch.position) <= fix.positionBound(age: 0))
  }
  #expect(tracker.spinStep == nil)
  for (indices, step) in [([4], DroneTracker.SpinStep.left), ([0], .right), ([0, 8], .relocate)] {
    var missing = scan
    missing.keyframes = indices.map { keys[$0] }
    try? tracker.begin(scan: missing, profile: Room.profile)
    #expect(!tracker.startCheck.goodEnough)
    #expect(tracker.spinStep == step)
  }
  for mode in 0...3 {
    var bad = scan
    for i in keys.indices {
      switch mode {
      case 0: bad.keyframes[i] = keys[0]
      case 1: bad.keyframes[i].depth.positionBound = nil
      case 2: bad.keyframes[i].depth.camera.position *= 0.005
      default: bad.keyframes[i].depth.camera.rotation.x = .nan
      }
    }
    try? tracker.begin(scan: bad, profile: Room.profile)
    #expect(!tracker.startCheck.goodEnough)
    #expect(!tracker.track(frame, telemetry: packet).usableLock)
  }
}

@Test func distantPhoneParallax() async throws {
  try await distantScene(DroneTracker())
}

@Test func emptyWallGetsNoExploratorySteps() async throws {
  var wall = Room.view(Room.pose(), 0)
  wall.picture.luma = wall.picture.luma.map { _ in 100 }
  wall.depth.positionBound = 0.01
  let tracker = DroneTracker()
  try? await tracker.begin(scan: Room.scan([wall]), profile: Room.profile)
  #expect(await tracker.spinStep == .relocate)
  #expect(await tracker.suggestedPad == nil)
}

@Test func samePadNeverReversesAdvice() {
  var plan = PadAdvice()
  #expect(plan.choose(11, 42, at: .zero, frames: 5) == .right)
  #expect(plan.choose(52, 29, at: .zero, frames: 6) == .right)
  #expect(plan.choose(52, 23, at: .zero, frames: 7) == .relocate)
  #expect(plan.choose(52, 23, at: [1, 0, 0], frames: 8) == .left)
}
