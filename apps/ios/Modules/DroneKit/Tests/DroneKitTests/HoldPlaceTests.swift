import Foundation
import Testing
@testable import DroneKit

/// A room along x that is open to the body but, once `tight`, not to the
/// margins around it. That is how a cell beside the hover place closes it.
private struct Beside: FreeSpace {
  var wall = 20.0          // downwind
  var person: Double?      // closes everything upwind of this x
  var tight = false
  var ceiling: Double? { 4 }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    if tight && h.x > 0.42 { return 0 }
    let low = min(p.x, p.x + u.x * limit) - h.x, high = max(p.x, p.x + u.x * limit) + h.x
    if high >= wall { return 0 }
    if let person, low <= person { return 0 }
    return limit
  }
}

private enum Event: CaseIterable { case none, wall, person, lost }

/// Two flights from the cloud, 2026-12-31: blown 2 m in noWayHome with a good
/// position, and 47 cm while blocked without one steering tick.
@Test(arguments: [(false, 0.06), (true, 0.06), (true, 0.08), (true, 0.01), (false, 0.01)])
func holdPlaceWhileRefused(blocked: Bool, drift: Double) {
  for event in Event.allCases {
    for phase in [FlightWish.Phase.hover, .turn] where phase == .hover || !blocked {
      var profile = testProfile
      profile.flightSeconds = 2400
      var f = Fixture(core: testCore(profile))
      f.prime()
      f.pose.velocityError = 0.01
      var x = 0.0, v = 0.0, far = 0.0, leans = 0, late = 0, closed = 0, land: Double?
      for tick in 0..<2400 where land == nil {
        let t = Double(tick) / 20
        let after = t >= 8
        var space = Beside(wall: event == .wall ? 1 : 20, tight: blocked && t > 2)
        if after, event == .person { space.person = -0.2 }
        f.telemetry.receivedAt = 1 + t
        f.telemetry.velocity = [(v * 10).rounded() / 10, 0, 0]
        f.pose.time = 1 + t
        f.pose.state = after && event == .lost ? .lost : .locked
        f.pose.body?.position = [x, 0, 0]
        f.pose.velocity = [v, 0, 0]
        let d = f.core.step(now: 1 + t, wish: .init(phase: phase, turn: phase == .turn ? 0.3 : 0),
          pose: f.pose, telemetry: f.telemetry, pictureAt: 1 + t, space: space, appAt: 1 + t,
          returnSeconds: blocked ? 0 : nil)
        #expect(d.sticks.forward == 0 && d.sticks.right <= 0 && d.sticks.right >= -0.2)
        if d.sticks.right != 0 { leans += 1; if after { late += 1 }; if t > 2.5 { closed += 1 } }
        if d.action == .land { land = t }
        v = drift + d.sticks.right
        x += v / 20
        far = max(far, abs(x))
      }
      let row = "\(event) \(blocked ? "blocked" : "noWayHome") \(phase) \(drift): \(far) LAND \(land ?? -1) leans \(leans) late \(late)"
      if attacks { print("HOLD", row) }
      // Most of it after the margins closed: that wait holds its place too.
      // At 8 cm/s the slowest way down asks for LAND before they close.
      let soon = event == .wall && drift > 0.07
      #expect(far < 0.6 && leans > 15 && (closed > 15 || soon), "\(row)")
      // The descent goes on drifting. It must still end short of the wall.
      if event == .wall { #expect(far + drift * 5.5 + 0.14 < 1, "\(row)") }
      if event == .lost { #expect(late == 0 && land != nil && land! < 20, "\(row)") }
      if event == .person && drift > 0.05 { #expect(late == 0 && land != nil, "\(row)") }
    }
  }
}

/// Half a metre off the place counts in every state that waits.
@Test func holdPlaceLimitRunsBeforeEveryReturn() {
  for wait in ["noWayHome", "blocked", "height", "land", "stop", "person", "turn"] {
    var profile = testProfile
    profile.flightSeconds = 2400
    var f = Fixture(core: testCore(profile))
    f.prime()
    f.showPad = false
    f.pose.velocityError = 0.01
    var space = Beside()
    space.tight = wait == "blocked"
    var land: Double?
    for tick in 0..<1200 where land == nil {
      let t = Double(tick) / 20
      // A person stands upwind the whole time, so nothing may steer back.
      let x = max(0, t - 5) * 0.03
      space.person = x - 0.15
      f.telemetry.receivedAt = 1 + t
      f.telemetry.height = wait == "height" && t > 3 ? 1.18 : 1
      f.pose.time = 1 + t
      f.pose.body?.position = [x, 0, 0]
      f.pose.velocity = [x > 0 ? 0.03 : 0, 0, 0]
      let phase: FlightWish.Phase = wait == "land" ? .land : wait == "turn" ? .turn : .hover
      let command: FlightGuardCore.OperatorCommand = t != 3 ? .none
        : wait == "stop" ? .stop : wait == "person" ? .land : .none
      let d = f.core.step(now: 1 + t, wish: .init(phase: phase, turn: wait == "turn" ? 0.3 : 0),
        pose: f.pose, telemetry: f.telemetry, pictureAt: 1 + t, space: space, appAt: 1 + t,
        command: command, returnSeconds: wait == "noWayHome" || wait == "turn" ? nil : 0)
      #expect(d.sticks.right == 0 && d.sticks.forward == 0, "\(wait) \(t)")
      if d.action == .land { land = x }
    }
    #expect(land.map { $0 < 0.56 } == true, "\(wait) \(land ?? -1)")
  }
}

/// Only air the body was in, and only for ten seconds.
@Test func flownAirEndsWithDistanceAndTime() {
  var air = FlownAir()
  for i in 0...20 { air.add(Double(i) / 10, [Double(i) * 0.02, 0, 0]) }
  #expect(air.covers(from: [0.4, 0, 0], to: .zero, at: 2))
  #expect(!air.covers(from: [0.4, 0, 0], to: [-0.1, 0, 0], at: 2))
  #expect(!air.covers(from: [0.4, 0, 0.1], to: [0, 0, 0.1], at: 2))
  #expect(!air.covers(from: [0.4, 0.2, 0], to: [0, 0.2, 0], at: 2))
  #expect(!air.covers(from: [0.4, 0, 0], to: .zero, at: 11))
}

/// Waiting over a pad for proof or a person used to let the aircraft go: two
/// calm homes ended 106 and 142 cm from their start.
@Test func holdPlaceWhileALandingWaits() {
  for command in [FlightGuardCore.OperatorCommand.none, .land, .stop] {
    for drift in [0.005, 0.01] {
      var profile = testProfile
      profile.flightSeconds = 2400
      var f = Fixture(core: testCore(profile, padPicture: .required))
      f.prime()
      f.pose.velocityError = 0.01
      var x = 0.0, v = 0.0, far = 0.0, land: Double?
      for tick in 0..<12000 where land == nil {
        let t = Double(tick) / 20
        f.telemetry.receivedAt = 1 + t
        f.pose.time = 1 + t
        f.pose.body?.position = [x, 0, 0]
        f.pose.velocity = [v, 0, 0]
        let d = f.core.step(now: 1 + t, wish: .init(phase: command == .none ? .land : .hover), pose: f.pose,
          telemetry: f.telemetry, pictureAt: 1 + t, space: Beside(), appAt: 1 + t,
          command: t == 1 ? command : .none, returnSeconds: 0)
        if d.action == .land { land = t }
        v = drift + d.sticks.right
        x += v / 20
        far = max(far, abs(x))
      }
      let row = "\(command) \(drift): \(far) LAND \(land ?? -1)"
      if attacks { print("HOLD wait", row) }
      #expect(far < 0.6, "\(row)")
      // Half a metre of unconfirmed steering comes first, then half a metre of
      // drift. Without a hold in this wait it would be the drift alone.
      #expect((land ?? 600) > 0.8 / drift, "\(row)")
    }
  }
}
