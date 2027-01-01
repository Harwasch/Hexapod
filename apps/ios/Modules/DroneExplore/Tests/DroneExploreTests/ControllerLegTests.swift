import DroneKit
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private func leg(
  _ controller: inout ControllerLeg, from p: Point = .zero, to goal: Point = [0.6, 0, 0.8],
  time: Double = 1, yaw: Double = 0, heading: Double = 0, cap: Double = 0.4,
  fits: (Point) -> Bool = { _ in true }
) -> Point? {
  controller.velocity(
    from: p, to: goal, poseYaw: yaw, packetYaw: heading, picture: time, limit: cap, fits: fits)
}

@Test func controllerLegUsesTheMeasurementGridEvenWithRotatedCamera() throws {
  var c = ControllerLeg()
  let start = try #require(leg(&c, yaw: 1.3, heading: 1.3))
  #expect(start.x == 0 && start.y == 0 && start.z > 0)
  var rotated = ControllerLeg()
  let offset = try #require(leg(&rotated, yaw: 1.34, heading: 1.3))
  #expect(abs(atan2(-offset.x, offset.z) - 0.04) < 1e-8)
  #expect(leg(&rotated, time: 1.1, heading: .nan) == nil)
}

@Test func controllerLegKeepsOneAxisToTheBendAndBrakesBeforeTheNext() throws {
  var c = ControllerLeg()
  let start = try #require(leg(&c))
  let cruise = try #require(leg(&c, from: [0, 0, 0.35], time: 1.2))
  #expect(cruise.x == 0 && cruise.z > start.z)
  let end = try #require(leg(&c, from: [0, 0, 0.71], time: 1.4))
  #expect(end.x == 0 && end.z > 0 && end.z < cruise.z)
  let next = try #require(leg(&c, from: [0, 0, 0.76], time: 1.5))
  #expect(next.x > 0 && next.z == 0 && next.length <= start.length)
  var drift = DriftControl()
  func shape(_ v: Point, _ t: Double) -> FlightWish {
    drift.shape(.init(phase: .explore, velocity: v), position: .zero,
      visual: .zero, controller: .zero, picture: t, telemetry: t, now: t) { _, s in s }
  }
  _ = shape(start, 1)
  #expect(shape(cruise, 1.2).velocity.z > 0)
  #expect(shape(next, 1.3).phase == .hover)
}

@Test func controllerLegCannotReuseClearanceOrAccelerateOnReplayedPictures() throws {
  var c = ControllerLeg()
  let first = try #require(leg(&c, cap: 0.065) { $0.z == 0 })
  #expect(first.x > 0 && first.length <= 0.065)
  #expect(leg(&c, time: 1) == nil)
  #expect(leg(&c, time: 0.9) == nil)
  #expect(leg(&c, time: 1.1) { _ in false } == nil)
  #expect(leg(&c, time: 1.2, cap: .nan) == nil)
  #expect(leg(&c, time: 1.3, yaw: .nan) == nil)
}

@Test func controllerLegTracksTheDecodedAxisAcrossBinsAndBothGainExtremes() throws {
  // The FC packet rounds forward/right/down, then reports body velocity.
  // At 10 cm/s a diagonal with a 4 cm/s bias can lose a whole component.
  // On one axis every nonzero rounded speed has the same direction.
  for yaw in [0.0, 1.2, -2.8] {
    let body = SimulatedWorld.pose(at: .zero, yaw: yaw)
    let reported = yaw + 0.045
    var c = ControllerLeg()
    let chosen = try #require(leg(&c, yaw: yaw, heading: reported))
    for speed in [0.1, 0.15, 0.2, 0.3, 0.4] {
      for gain in [0.95, 1.05] {
        for bias in [-0.04, 0.04] {
          let forward = ((-speed * gain + bias) * 10).rounded() / 10
          let right = (bias * 10).rounded() / 10
          let local = Point(
            cos(reported) * right - sin(reported) * forward, 0,
            -cos(reported) * forward - sin(reported) * right)
          let fc = DriftControl.worldVelocity(local, body: body)
          #expect(fc.length > 0.03)
          #expect((fc * chosen).sum() >= fc.length * chosen.length * cos(0.1))
        }
      }
    }
  }
}
