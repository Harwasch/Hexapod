import Foundation
import Testing
@testable import DroneKit

var neoProfile: DroneProfile {
  var profile = transitionProfile
  profile.halfExtents = DroneProfile.neo2HalfExtents
  return profile
}

@Test func installedOutlineAndUncertainHeading() {
  let p = neoProfile, h = p.halfExtents
  #expect(abs(h.x - 0.0905) < 1e-12 && abs(h.z - 0.0885) < 1e-12 && h.y == 0.032)
  let r = hypot(h.x, h.z)
  let corner = hypot(r, h.y)
  for yaw in [Double.nan, .infinity, -.infinity] {
    #expect(p.yawEnvelope(heading: yaw, uncertainty: 0).x == r)
  }
  let lost = p.sweptBody(heading: nil, age: 0, rate: 0, tilt: 0)
  let late = p.sweptBody(heading: 0, age: 0.4, rate: 1, tilt: 0)
  #expect(lost.x == corner && late.x == corner)
  let level = p.sweptBody(heading: 0, age: 0, rate: 0, tilt: 0)
  #expect(level.x < r && level.x > h.x && level.z < level.x)
  for (rate, age) in [(0.0, 0.0), (0.3, 0.15), (0.55, 0.27)] {
    let bounds = p.sweptBody(heading: 0, age: age, rate: rate, tilt: 0)
    let angle = 0.15 + rate * (age + 0.63)
    let expected = h.x * cos(angle) + h.z * sin(angle) + r * (1 - cos(0.2)) + h.y * sin(0.2)
    #expect(abs(bounds.x - min(corner, expected)) < 1e-12)
    #expect(bounds.y >= r * sin(0.2) + h.y * cos(0.2))
  }
  var real = p
  real.simulated = false
  #expect(real.sweptBody(heading: 0, age: 0, rate: 0, tilt: 0).min() == corner)
  #expect(transitionProfile.sweptBody(heading: 0, age: 0, rate: 0, tilt: 0).x > 0.19)
}

@Test func headingBiasLagAndStoredTurnCannotHideACorner() {
  var f = Fixture(core: testCore(neoProfile))
  f.prime()
  f.pose.velocity = .zero
  f.pose.velocityError = 0.01
  f.wish.velocity = [0, 0, -0.1]
  var room = TransitionRoom()
  room.low.y = -0.85
  let extra = 1 + 0.085 * 0.57
  room.high.x = extra + 0.397
  #expect(issueTransition(f, room: room).sticks == .neutral) // wash as well as room air
  room.high.x = extra + 0.439
  #expect(issueTransition(f, room: room).sticks.forward > 0)
  var biased = f
  biased.telemetry.attitude = [0, 0.151, 0]
  #expect(issueTransition(biased).reason == .stale)
  biased.telemetry.attitude = [0, 0.149, 0]
  #expect(issueTransition(biased, room: room).sticks.forward > 0)
  var turning = f
  turning.wish = .init(phase: .turn, turn: 1)
  #expect(turning.step(0).sticks.turn > 0)
  turning.wish = f.wish
  #expect(issueTransition(turning, room: room).sticks == .neutral)
  #expect(issueTransition(f, room: room, age: 0.35).sticks == .neutral)
}

@Test func centredDoorAndRoomRequireStrictClearanceEvenAtCrawl() {
  var f = Fixture(core: testCore(neoProfile))
  f.prime()
  f.pose.velocity = .zero
  f.pose.velocityError = 0.01
  f.wish.velocity = [0,0,-0.001]
  for width in [80, 86, 87, 100, 120, 146] {
    var door = TransitionRoom()
    door.high.x = Double(width) / 200
    door.low.x = -door.high.x
    let pass = issueTransition(f, room: door).sticks.forward > 0
    #expect(!pass)
  }
  // Express each endpoint in local coordinates. A convex square also
  // contains every intervening box. Move along the longer hull dimension.
  for width in [136, 137] {
    for offset in [-0.25, 0.25] {
      var room = TransitionRoom()
      let half = Double(width) / 200
      room.low = [-half - offset, -1.35, -half]
      room.high = [half - offset, 1.35, half]
      f.wish.velocity = [0.001,0,0]
      let pass = issueTransition(f, room: room).sticks.right > 0
      #expect(!pass)
    }
  }
}

@Test func largerSimulatedVehicleKeepsItsOwnYawAndTiltGeometry() {
  let p = transitionProfile
  let r = hypot(0.14, 0.14)
  for tilt in [0.0, 0.3, 0.6] {
    let h = p.sweptBody(heading: 0, age: 0.1, rate: 0.5, tilt: tilt)
    #expect(h.x == r + 0.06 * sin(tilt) && h.z == h.x)
    #expect(h.y == 0.06 + r * sin(tilt))
  }
}
