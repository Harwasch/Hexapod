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

/// Explore at zero speed is a hover, whatever its name. Small steps and a
/// long turn take no place away.
@Test(arguments: ["explore", "home", "turn", "steps"]) func holdRoomWhateverTheWishIsCalled(name: String) {
  for closed in [false, true] {
    var a = Flight(), land: Double?, leans = 0
    while a.t < 90, land == nil {
      if a.t > 3 { a.wind = 0.03 }
      if closed { a.space.upwind = a.x - 0.2 }
      let step = name == "steps" && a.t.truncatingRemainder(dividingBy: 2) < 0.04
      let d = a.tick(name == "home" ? .init(phase: .goHome) : name == "turn" ? .init(phase: .explore, turn: 0.5)
        : step || name == "explore" ? .init(phase: .explore, velocity: step ? [0, 0, -0.02] : .zero) : .init(phase: .hover))
      if d.action == .land { land = a.x }
      if d.sticks.right != 0 || d.sticks.forward != 0, !step { leans += 1 }
    }
    #expect(abs(a.x) < 0.6 && land != nil, "\(name) closed \(closed): \(a.x)")
    #expect(closed == (leans == 0), "\(name) closed \(closed): \(leans)")
  }
}

/// The way down still fits when it begins, at any distance from the place.
@Test func holdRoomLandsWhileTheDescentStillFits() {
  for wind in [0.06, 0.12, 0.2] { for wall in [0.8, 1, 1.25, 1.5] { for gap in [0.0, 0.3] {
    var a = Flight(), land: Double?
    a.space.wall = wall
    while a.t < 60, land == nil {
      if a.t > 3 { a.wind = wind }
      // Nobody can steer back, so only the sum decides.
      a.space.upwind = a.x - 0.2
      a.lost = gap > 0 && a.t > 4 && a.t.truncatingRemainder(dividingBy: 2) < gap
      if a.tick().action == .land { land = a.x }
    }
    let end = a.x + wind * (1 / 0.35 + 0.25)
    // A second to see the wind and the way down are more than this room has.
    if wall - 0.1 < wind * (1 / 0.35 + 0.25 + 1) { continue }
    #expect(land != nil && end + 0.09 < wall, "wind \(wind) wall \(wall) gap \(gap): LAND \(land ?? -1) ends \(end)")
    // Not before the sum asks for it either: 0.14 to 0.32 m box and error, and
    // the drift known to within twice the 3 cm of both places after a second.
    if wall >= 1.5, wind < 0.1 { #expect(a.x > 0.25, "wind \(wind) gap \(gap): \(a.x)") }
  } } }
}

/// One tick of outward speed, or a gust the hold can answer, lands nobody.
@Test func holdRoomSurvivesAGustItCanAnswer() {
  // The same gust for ever would carry a landing 3.4 s further.
  for (wall, gust) in [(1.5, 0.15), (2.5, 0.25)] {
    var a = Flight()
    a.space.wall = wall
    while a.t < 30 {
      a.wind = a.t > 8 && a.t < 9 ? gust : 0
      let d = a.tick()
      #expect(d.action == .none, "wall \(wall) at \(a.t), off \(a.x)")
      if d.action != .none { break }
    }
    #expect(abs(a.x) < 0.1, "\(a.x)")
  }
}

/// Every steering after a wind ended is charged once the wind stays silent,
/// so gusts cannot pay for a sliding camera again and again.
@Test func holdRoomChargesASlideBehindEveryGust() {
  var a = Flight(), land: Double?
  a.slide = 0.045
  while a.t < 300, land == nil {
    a.wind = a.t.truncatingRemainder(dividingBy: 6) < 0.6 ? 0.2 : 0
    if a.tick().action == .land { land = a.t }
  }
  #expect(land != nil, "still up, truly at \(a.x)")
  #expect(abs(a.x) < 1, "\(a.x)")
}

/// A Stop that waits with the margins closed and the aircraft 20 cm off. The
/// way back through air it was just in keeps every check of its own.
@Test func holdRoomTightWayBackKeepsItsChecks() {
  enum Case: CaseIterable { case open, unsure, near, vague, roof, fence, lost }
  for what in Case.allCases {
    var a = Flight(area: rectangle(x: -0.5...10)), leans = 0, soon = 0, fastest = 0.0
    a.space.tight = true
    while a.t < 11.5 {
      if abs(a.t - 1) < 0.01 { a.command = .stop }
      // A whole count, so the controller and the camera agree on it.
      a.wind = a.t > 7.5 && a.t < 9.47 ? 0.1 : 0
      a.space.upwind = a.t < 9.47 ? a.x - 0.2 : what == .near || what == .vague ? -0.2 : -20
      if a.t > 9.47 {
        if what == .unsure { a.f.pose.confidence = 0.7 }
        if what == .vague { a.f.pose.error = 0.04 }
        if what == .roof { a.space.roof = 0.05 }
      }
      if abs(a.t - 9.3) < 0.01, what == .fence { a.f.core.tightenTie(error: 0.35, displacement: 0) }
      a.lost = what == .lost && (9.47..<9.8).contains(a.t)
      let t = a.t, d = a.tick()
      if d.sticks.right != 0 { leans += 1; if t < 10.7 { soon += 1 } }
      fastest = max(fastest, abs(d.sticks.right))
    }
    let row = "\(what): \(leans) ticks, \(soon) soon, \(fastest) m/s, off \(a.x)"
    switch what {
    case .open, .near: #expect(soon > 15 && fastest > 0.1 && fastest <= 0.15, "\(row)")
    case .unsure: #expect(soon > 15 && fastest <= 0.105, "\(row)")
    case .vague, .roof, .fence: #expect(leans == 0, "\(row)")
    case .lost: #expect(soon == 0 && leans > 0, "\(row)")
    }
  }
}

/// Once it lost half a metre the place is given up, even if the aircraft does
/// not follow the LAND and the way back opens.
@Test func holdRoomGivesUpAPlaceBeyondHalfAMetre() {
  var a = Flight(), land: Double?, leans = 0
  while a.t < 40 {
    a.wind = a.t > 3 && land == nil ? 0.1 : 0
    a.space.upwind = land == nil ? a.x - 0.2 : -20
    let d = a.tick()
    if d.action == .land { land = land ?? a.t }
    if d.sticks.right != 0 { leans += 1 }
  }
  #expect(land != nil && a.x > 0.5 && leans == 0, "\(a.x) \(leans)")
}

@Test func provedDriftBoundsTheWindAndNothingElse() {
  // Short fixes between long losses: bounded from above, never restarted.
  var d = ProvedDrift()
  for i in 0..<200 where i % 20 < 4 {
    let t = Double(i) / 20
    d.add(t, [0.12 * t + 0.02 * sin(t * 9), 0, 0], error: 0.03)
  }
  #expect((0.12...0.14).contains(d.drift.x) && d.drift.z == 0, "\(d.drift)")
  // Standing still inside both errors is no drift.
  d = ProvedDrift()
  for i in 0..<200 { d.add(Double(i) / 20, [0.025 * sin(Double(i)), 0, 0], error: 0.03) }
  #expect(d.drift == .zero)
  // Held against the wind by our own steering: the wind stays visible.
  d = ProvedDrift()
  (d.command, d.leaning) = ([-0.1, 0, 0], true)
  for i in 0..<200 { d.steered(0.05); d.add(Double(i) / 20, .zero, error: 0.03) }
  #expect((0.1...0.12).contains(d.drift.x), "\(d.drift)")
  // A commanded journey is none.
  d = ProvedDrift()
  d.command = [0.3, 0, 0]
  for i in 0..<200 { d.steered(0.05); d.add(Double(i) / 20, [0.3 * Double(i) / 20, 0, 0], error: 0.03) }
  #expect(d.drift == .zero, "\(d.drift)")
  // The wind turned two seconds ago: the newest places decide.
  d = ProvedDrift()
  for i in 0..<200 {
    let t = Double(i) / 20
    d.add(t, [0.2 * (t < 8 ? t : 16 - t), 0, 0], error: 0.03)
  }
  #expect(d.drift.x < -0.15 && d.drift.x > -0.25, "\(d.drift)")
}
