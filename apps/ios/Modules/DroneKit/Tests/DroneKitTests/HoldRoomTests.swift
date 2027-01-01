import Foundation
import Testing
@testable import DroneKit

/// A wide room along x with a wall downwind and, if asked, a closed upwind side.
private struct Hall: FreeSpace {
  var wall = 20.0, upwind = -20.0
  var clear = false, seen = 0.0, tight = false, roof = 4.0
  var ceiling: Double? { roof }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft {
    clear ? .clear(surfaceHeight: -1, seenAt: seen) : .unknown
  }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    !(tight && h.x > 0.25) && min(p.x, p.x + u.x * limit) - h.x > upwind && max(p.x, p.x + u.x * limit) + h.x < wall ? limit : 0
  }
}

/// The aircraft: wind along x plus obeyed sticks, seen by both sensors. A
/// slide moves only the camera.
private struct Flight {
  var f: Fixture, t = 0.0, x = 0.0, z = 0.0, v = 0.0, w = 0.0, yaw = 0.0, slid = 0.0, slide = 0.0
  var wind = 0.0, space = Hall(), lost = false, command = FlightGuardCore.OperatorCommand.none
  init(area: AreaProposal = rectangle()) {
    var profile = testProfile
    profile.flightSeconds = 2400
    f = Fixture(core: testCore(profile, draft: testDraft(area), padPicture: .notConnected))
    f.prime()
    f.pose.velocityError = 0.01
  }
  mutating func tick(_ wish: FlightWish = .init(phase: .hover)) -> FlightGuardCore.Decision {
    space.seen = 1 + t
    f.telemetry.receivedAt = 1 + t
    let (c, s) = (cos(yaw), sin(yaw))
    func read(_ v: Double) -> Double { (v * 10).rounded() / 10 }
    f.telemetry.velocity = [read(v * c + w * s), 0, read(w * c - v * s)]
    f.telemetry.attitude = [0, yaw, 0]
    f.pose.time = 1 + t
    f.pose.state = lost ? .lost : .locked
    f.pose.body = Pose(position: [x + slid, 0, z], rotation: [0, -sin(yaw / 2), 0, cos(yaw / 2)])
    f.pose.velocity = [v + slide, 0, w]
    let d = f.core.step(now: 1 + t, wish: wish, pose: f.pose, telemetry: f.telemetry, pictureAt: 1 + t,
      space: space, appAt: 1 + t, command: command, returnSeconds: 0)
    command = .none
    // Full stick is 1 m/s and 1 rad/s here.
    v = wind + d.sticks.right * c + d.sticks.forward * s
    w = d.sticks.right * s - d.sticks.forward * c
    (x, z, yaw) = (x + v / 20, z + w / 20, yaw + d.sticks.turn / 20)
    (slid, t) = (slid + slide / 20, t + 0.05)
    return d
  }
}

/// The aircraft never followed a LAND over clear ground, then the proof went.
/// The place counts again: held while it can be, and down at half a metre.
@Test(arguments: [0.01, 0.03, 0.06, 0.12]) func holdRoomAfterALandNobodyFollowed(wind: Double) {
  for stopped in [false, true] { for closed in [false, true] {
    var a = Flight()
    a.space.clear = true
    var first: Double?, again: Double?, leans = 0
    while a.t < 90, again == nil {
      if a.t > 5 { a.wind = wind }
      if abs(a.t - 6) < 0.01 { a.command = .land }
      if let first, abs(a.t - first - 0.2) < 0.01, stopped { a.command = .stop }
      if first != nil { a.space.clear = false; if closed { a.space.upwind = a.x - 0.2 } }
      let d = a.tick()
      if d.action == .land { if first == nil { first = a.t } else { again = a.x } }
      if first != nil, d.sticks.right != 0 { leans += 1 }
    }
    let row = "wind \(wind) stopped \(stopped) closed \(closed): off \(a.x) again \(again ?? -1) leans \(leans)"
    #expect(first != nil && abs(a.x) < 0.6, "\(row)")
    #expect(closed ? leans == 0 && again != nil : leans > 0, "\(row)")
  } }
}

