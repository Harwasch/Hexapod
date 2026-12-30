import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

private func tiltedView(_ angle: Double, _ pitch: Double, _ time: Double) -> SpinScan.Keyframe {
  let p = SIMD3<Double>(sin(angle) * cos(pitch), sin(pitch), -cos(angle) * cos(pitch)) * 0.1
  return SimulatedWorld().render(
    camera: SimulatedWorld.pose(at: p + [0, 1.3, 0], yaw: angle, pitch: pitch), time: time,
    rgb: false)
}

@Test func turningDoesNotMoveBodyCentre() async throws {
  let tracker = DroneTracker(cameraOffset: .init(0, 0, -0.1))
  let views = (0...5).map {
    tiltedView(0.07 * Double($0), -0.32 + Double($0) * 0.03, 0.1 * Double($0))
  }
  try await tracker.begin(scan: Room.scan(views), profile: SimulatedWorld.profile)
  for (i, v) in views.enumerated() {
    let t = Telemetry(
      receivedAt: v.picture.time, flight: .flying, height: 1.3, velocity: .zero, attitude: .zero,
      gimbalPitch: -0.32 + Double(i) * 0.03)
    let result = await tracker.track(v.picture, telemetry: t)
    let body = try #require(result.body)
    let camera = try #require(result.camera)
    #expect(distance(body.position - [0, 1.3, 0]) < 0.025)
    #expect(distance(camera.position - v.depth.camera.position) < 0.025)
    #expect(distance(result.velocity ?? .zero) < 0.15)
  }
}

@Test func invalidLeverArm() async {
  let tracker = DroneTracker(cameraOffset: .init(.nan, 0, 0))
  await #expect(throws: DroneFailure.self) {
    try await tracker.begin(scan: Room.scan([Room.view(Room.pose(), 0)]), profile: Room.profile)
  }
}
