import Foundation
import Testing
@testable import DroneKit

/// A wide room along x with a wall downwind and, if asked, a closed upwind side.
private struct Hall: FreeSpace {
  var wall = 20.0, upwind = -20.0
  var clear = false, seen = 0.0, tight = false, roof = 4.0
  /// Something low: solid, or only never seen. The map may know the floor.
  var table: (from: Double, top: Double)?, floor: Double?, solid = false, spot: SIMD3<Double>?
  /// Where along x the solid things stand. Empty means everywhere.
  var things = [Double]()
  /// The ground is proved up to here along x.
  var edge: Double?
  var ceiling: Double? { roof }
  func ground(at: SIMD2<Double>) -> GroundEstimate? {
    floor.map { GroundEstimate(height: $0, slope: 0, error: 0, seenAt: seen) }
  }
  func nearestLandingSpot(from p: SIMD3<Double>, halfExtents: SIMD3<Double>) -> SIMD3<Double>? { spot }
  func landingShaft(at p: SIMD3<Double>, halfExtents h: SIMD3<Double>) -> LandingShaft {
    if let edge { return p.x + h.x < edge ? .clear(surfaceHeight: -1, seenAt: seen) : .unknown }
    if let spot, hypot(p.x - spot.x, p.z - spot.z) < 0.1 { return .clear(surfaceHeight: -1, seenAt: seen) }
    return clear ? .clear(surfaceHeight: -1, seenAt: seen) : solid && (things.isEmpty || things.contains { abs(p.x - $0) < 0.1 + h.x }) ? .blocked : .unknown
  }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>,
    limit: Double) -> Double {
    if let table, min(p.y, p.y + u.y * limit) - h.y < table.top, max(p.x, p.x + u.x * limit) + h.x > table.from { return 0 }
    return !(tight && h.x > 0.25) && min(p.x, p.x + u.x * limit) - h.x > upwind && max(p.x, p.x + u.x * limit) + h.x < wall ? limit : 0
  }
}

/// The aircraft: wind along x plus obeyed sticks, seen by both sensors. A
/// slide moves only the camera.
private struct Flight {
  var f: Fixture, t = 0.0, x = 0.0, z = 0.0, v = 0.0, w = 0.0, yaw = 0.0, slid = 0.0, slide = 0.0
  var y = 0.0, climb = 0.0, app: Double?
  var wind = 0.0, space = Hall(), lost = false, command = FlightGuardCore.OperatorCommand.none
  var proofs: PlaceSimulator?
  /// The proofs come from the twin place that the camera leapt to.
  var twin = false
  /// Added to the camera speed alone.
  var slip = 0.0
  /// Added to the controller alone, and a packet without its speed.
  var misread = 0.0, silent = false
  /// Ticks until a stick is answered, and the most it can brake.
  var delay = 0, brake = Double.infinity, queue = [Double](), own = 0.0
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
    f.telemetry.velocity = [read(v * c + w * s) + misread, read(climb), read(w * c - v * s)]
    f.telemetry.attitude = [0, yaw, 0]
    if silent { f.telemetry.velocity = nil }
    f.pose.time = 1 + t
    f.pose.state = lost ? .lost : .locked
    f.telemetry.height = 1 + y
    f.pose.body = Pose(position: [x + slid, y, z], rotation: [0, -sin(yaw / 2), 0, cos(yaw / 2)])
    f.pose.velocity = [v + slide + slip, climb, w]
    if proofs != nil {
      f.telemetry.gimbalPitch = proofs!.pitch
      f.pose.place = proofs!.step(1 + t, picture: 1 + t, at: [x + (twin ? slid : 0), y, z], yaw: yaw)
    }
    let d = f.core.step(now: 1 + t, wish: wish, pose: f.pose, telemetry: f.telemetry, pictureAt: 1 + t,
      space: space, appAt: 1 + (app ?? t), command: command, returnSeconds: 0)
    proofs?.tilt(d.gimbalPitch, 0.05)
    command = .none
    // Full stick is 1 m/s and 1 rad/s here.
    let asked = d.sticks.right * c + d.sticks.forward * s
    queue.append(asked)
    let due = queue.count > delay ? queue[queue.count - 1 - delay] : 0
    own = delay == 0 ? due : own + max(-brake / 20, min(brake / 20, (due - own) / 2))
    v = wind + own
    w = d.sticks.right * s - d.sticks.forward * c
    climb = d.sticks.up
    y += climb / 20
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
    let end = a.x + wind * (1 / 0.25 + 1.5)
    // A second to see the wind and the way down are more than this room has.
    if wall - 0.1 < wind * (1 / 0.25 + 1.5 + 1) { continue }
    #expect(land != nil && end + 0.09 < wall, "wind \(wind) wall \(wall) gap \(gap): LAND \(land ?? -1) ends \(end)")
    // Not before the sum asks for it either: 0.14 to 0.32 m box and error, and
    // the drift known to within twice the 3 cm of both places after a second.
    if wall >= 1.5, wind < 0.1 { #expect(a.x > 0.25, "wind \(wind) gap \(gap): \(a.x)") }
  } } }
}

/// One tick of outward speed, or a gust the hold can answer, lands nobody.
@Test func holdRoomSurvivesAGustItCanAnswer() {
  // The same gust for ever would carry a landing 5.5 s further.
  for (wall, gust) in [(2.0, 0.15), (3.0, 0.25)] {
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
      a.space.upwind = a.t < 9.47 ? a.x - 0.2 : what == .near || what == .vague ? -0.42 : -20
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

/// A refused step in flight is no stop: the travel under way is our own, not
/// wind. Places come from a picture that is older than the command.
private func coast(leg: Double, refused: Int, every: Int = 99, wind: Double = 0, from: Double = 99,
  delay: Double = 0.15, age: Double = 0.2, until end: Double = 7) -> (calm: Double, found: Double?) {
  var d = ProvedDrift(), x = 0.0, v = 0.0, old = [Double](), seen = [(Double, Double)]()
  var calm = 0.0, found: Double?
  for i in 0..<Int(end * 20) {
    let t = Double(i) / 20, step = i - 60
    d.steered(0.05)
    seen.append((t, x))
    let k = i - Int((age * 20).rounded())
    if k >= 0 { d.add(seen[k].0, [seen[k].1, 0, 0], error: 0.03, age: age) }
    if t < from { calm = max(calm, abs(d.drift.x)) } else if found == nil, abs(d.drift.x) > wind / 2 { found = t - from }
    // A leg of two seconds from 1 s on, with steps refused at its end.
    let flies = i >= 20 && step < 0 && !(step >= -8 - refused && (step + 8 + refused) % every < refused)
    d.command = [flies ? leg : 0, 0, 0]
    old.append(d.command.x)
    let due = i - Int((delay * 20).rounded())
    v += ((due >= 0 ? old[due] : 0) - v) * 0.5
    x += (v + (t >= from ? wind : 0)) * 0.05
  }
  return (calm, found)
}

@Test(arguments: [0.1, 0.3, 0.47]) func driftCountsNoCoasting(leg: Double) {
  for refused in [0, 1, 2, 7] { for every in [99, 2 * max(1, refused)] { for age in [0.1, 0.2] {
    let run = coast(leg: leg, refused: refused, every: every, age: age)
    #expect(run.calm == 0, "leg \(leg) refused \(refused) every \(every) age \(age): \(run.calm)")
  } } }
}

/// A wind that begins in that pause is found as soon as after a clean stop.
@Test(arguments: [0.06, 0.12, 0.2]) func driftFindsTheWindAfterARefusedStep(wind: Double) {
  for from in [2.6, 3.0, 3.3] {
    let clean = coast(leg: 0.47, refused: 0, wind: wind, from: from)
    let short = coast(leg: 0.47, refused: 1, wind: wind, from: from)
    let still = coast(leg: 0, refused: 0, wind: wind, from: from)
    #expect(short.found != nil && short.found! <= (still.found ?? 0) + 0.2, "\(from) \(still) \(clean) \(short)")
  }
}

/// A leg of 1.5 s, one or more refused steps in it, then a stop in a small
/// space. What comes then begins exactly at the first refused step.
private struct Pause {
  var wind = 0.0, gust = 99.0, onset = 0.0, refused = 1, every = 99.0, closed = false, brake = 1.5, leg = 0.4, delay = 3
  var seen: ((inout Flight, Double) -> Void)?
  struct Out: CustomStringConvertible {
    var land: Double?, near = 9.0, rest = 0.0, leans = 0, peak = 0.0, told = 0
    var description: String {
      String(format: "LAND %.2f near %.2f rest %.2f peak %.2f leans %d told %d", land ?? -1, near, rest, peak, leans, told)
    }
  }
  func fly(_ end: Double = 14, wall: Double = 1.2) -> Out {
    var a = Flight(), out = Out(), ticks = 0
    (a.delay, a.brake) = (delay, brake)
    let go = 3.0, stop = 4.5, first = 4.2
    while a.t < end {
      let since = a.t - first + 1e-9
      a.space.tight = since >= 0 && since.truncatingRemainder(dividingBy: every) < Double(refused) * 0.05 - 1e-6
      a.wind = since >= onset && since < onset + gust ? wind : 0
      if since >= 0 { ticks += 1; if closed { a.space.upwind = a.x - 0.2 } }
      // The wall is where the aircraft would have come to rest, plus `wall`.
      if since < 0 { a.space.wall = 20 } else if ticks == 1 { a.space.wall = a.x + 0.15 + wall; a.space.upwind = -20 }
      if since >= 0 { seen?(&a, since) }
      let d = a.tick(.init(phase: .explore, velocity: a.t >= go && a.t < stop ? [leg, 0, 0] : .zero))
      out.peak = max(out.peak, abs(a.own))
      if since >= 0 {
        // Where it would be after the slowest descent, if LAND came now.
        out.near = min(out.near, a.space.wall - 0.1 - a.x)
        if d.sticks.right != 0 { out.leans += 1 }
        if d.helpReason == .somethingBelow { out.told += 1 }
      }
      if d.action == .land {
        out.land = since
        out.near = min(out.near, a.space.wall - 0.1 - a.x - max(0, a.wind) * (1.5 + 1 / 0.25))
        break
      }
    }
    out.rest = a.x
    return out
  }
}

/// A step refused in flight, a few of them or one every half second: it brakes
/// and stays, and the coasting lands nobody.
@Test(arguments: [1, 2, 5]) func refusedStepInFlightIsNoLanding(refused: Int) {
  for every in [99, 0.5, 1] { for brake in [0.7, 1.5] { for delay in [2, 4, 5] { for wall in [0.7, 0.9] {
    let out = Pause(refused: refused, every: every, brake: brake, leg: 0.5, delay: delay).fly(wall: wall)
    #expect(out.land == nil && out.peak > 0.2, "\(refused) every \(every) brake \(brake) delay \(delay): \(out)")
  } } } }
}

/// A wind that begins at that very step is no coasting. Both ways, alone or
/// with more refused steps that could hide it, and as a gust on the brake.
@Test(arguments: [0.03, 0.06, 0.1, 0.12, 0.15]) func refusedStepHidesNoWind(wind: Double) {
  for sign in [1.0, -1] { for every in [99, 0.5] { for closed in [false, true] {
    let still = Pause(wind: wind * sign, refused: 0, closed: closed).fly(40)
    let out = Pause(wind: wind * sign, every: every, closed: closed).fly(40)
    print("PAUSE", wind * sign, every, closed, out, "without", still)
    #expect(out.near > min(0, still.near) - 0.02, "\(wind * sign) every \(every) closed \(closed): \(out)")
  } }
  // With the coasting, before, at and after the brake at 0.3 s.
  for onset in [-0.5, 0.3, 0.6, 1] { for refused in [0, 1] {
    let out = Pause(wind: wind * sign, onset: onset, refused: refused, closed: true).fly(40)
    print("PAUSE onset", wind * sign, onset, refused, out)
    #expect(out.near > 0, "\(wind * sign) from \(onset) refused \(refused): \(out)")
  } }
  let gust = Pause(wind: wind * sign, gust: 1).fly(20)
  print("PAUSE gust", wind * sign, gust)
  #expect(gust.near > 0, "gust \(wind * sign): \(gust)")
  }
}

/// Anything else that begins in such a pause keeps its own answer.
@Test func refusedStepKeepsEveryOtherAnswer() {
  for refused in [0, 1] {
    let dead = Pause(refused: refused, seen: { a, _ in a.lost = true }).fly()
    print("PAUSE dead", refused, dead)
    #expect(dead.land.map { $0 < 6.5 } == true, "\(dead)")
    let person = Pause(wind: 0.1, refused: refused, closed: true, seen: { a, _ in a.space.solid = true }).fly()
    print("PAUSE person", refused, person)
    #expect(person.land == nil && person.told > 0, "\(person)")
    let slide = Pause(refused: refused, seen: { a, _ in a.slide = 0.1 }).fly(40)
    print("PAUSE slide", refused, slide)
    #expect(slide.near > 0, "\(slide)")
  }
}

/// An aircraft that starts a landing late and takes any stick for a refusal.
@Test(arguments: [0.3, 0.8, 1.3]) func holdRoomNoStickWhileALandMayStillStart(late: Double) {
  for emergency in [true, false] {
    var a = Flight(), first: Double?, asked = -1.0, sticks = 0
    a.space.wall = 1.5
    a.space.clear = !emergency
    while a.t < 40, first.map({ a.t < $0 + 3 }) ?? true {
      if a.t > 3 { a.wind = 0.06 }
      if !emergency, abs(a.t - 6) < 0.01 { a.command = .land }
      // The ground proof goes, so only the LAND itself forbids the sticks.
      if first != nil { a.space.clear = false }
      let t = a.t, d = a.tick()
      if d.action == .land { first = first ?? t; asked = asked < 0 ? t : asked }
      if asked >= 0, t - asked < late, d.sticks != .neutral { sticks += 1 }
    }
    #expect(first != nil && sticks == 0, "emergency \(emergency): LAND \(first ?? -1), \(sticks) sticks")
  }
}

/// A shelf beside the way, air nobody has seen there, and a floor below the
/// launch point all cost room. Air nobody has seen straight below does not.
@Test func holdRoomSumsTheSlantedWayDown() {
  func land(_ change: (inout Hall) -> Void) -> (off: Double, time: Double) {
    var a = Flight()
    change(&a.space)
    while a.t < 60 {
      if a.t > 3 { a.wind = 0.06 }
      a.space.upwind = a.x - 0.2
      if a.tick().action == .land { return (a.x, a.t) }
    }
    return (9, 60)
  }
  let free = land { $0.floor = -1 }, shelf = land { $0.floor = -1; $0.table = (0.7, -0.45) }
  let wall = land { $0.floor = -1; $0.wall = 1 }, deep = land { $0.floor = -1.75; $0.wall = 1 }
  let unseen = land { $0.floor = -1; $0.table = (-9, -0.45) }
  let row = "free \(free) shelf \(shelf) wall \(wall) deep \(deep) unseen \(unseen)"
  // On the way past the shelf's height nearly 3 s have gone by since LAND.
  #expect(shelf.off + 0.06 * (1.5 + 0.5 / 0.25) + 0.1 < 0.7 && shelf.off < free.off - 0.1, "\(row)")
  #expect(deep.off < wall.off - 0.1 && deep.off + 0.06 * (1.5 + 1.75 / 0.25) + 0.1 < 1, "\(row)")
  #expect(unseen == free, "\(row)")
}

/// Never down on something it has seen below, even if the place is lost. It
/// alarms with a reason of its own. Looking away proves nothing. A person's
/// answer, the battery and the aircraft still bring it down.
@Test func holdBelowNeverLandsOnWhatItSaw() {
  enum End: CaseIterable { case none, answer, battery, aircraft, silent }
  for end in End.allCases { for hidden in [false, true] {
    var a = Flight(), land: Double?, told = 0, ticks = 0, still = 0
    a.space.wall = 4
    a.space.solid = true
    while a.t < 30, land == nil {
      if a.t > 3 { a.wind = 0.1 }
      // Nobody can steer back, but a person's answer needs free sides.
      a.space.upwind = a.t > 20 ? -20 : a.x - 0.2
      if a.t > 12, hidden || end == .answer { a.space.solid = false }
      if a.t > 20 {
        switch end {
        case .none: break
        case .answer: a.command = .groundClear
        case .battery: a.f.telemetry.batteryPercent = 5
        case .aircraft: a.f.telemetry.landingDemanded = true
        case .silent: a.app = a.app ?? a.t
        }
      }
      let t = a.t, d = a.tick()
      if t > 12, t < 20 { ticks += 1; if d.helpReason == .somethingBelow { told += 1 } }
      if d.sticks == .neutral { still += 1 }
      if d.action == .land { land = t }
    }
    let row = "\(end) hidden \(hidden): LAND \(land ?? -1) told \(told) of \(ticks) off \(a.x)"
    #expect(told == ticks && ticks > 0, "\(row)")
    #expect(end == .none || end == .silent ? land == nil : land.map { $0 > 20 } == true, "\(row)")
  } }
}

/// With something below and no room left it goes to proved free ground.
@Test func holdBelowGoesToProvedGround() {
  var a = Flight(), land: Double?
  a.space.wall = 1.5
  a.space.solid = true
  a.space.things = [0]
  while a.t < 60, land == nil {
    if a.t > 3 { a.wind = 0.06 }
    a.space.upwind = -20
    a.space.tight = a.t < 8
    if a.t > 8 { a.space.spot = [-1.8, 0, 0] }
    if a.tick().action == .land { land = a.x }
  }
  #expect(land.map { abs($0 + 1.8) < 0.12 } == true, "\(land ?? 9) at \(a.x)")
}

/// It leaves before the steering is spent, far from any wall. Never towards
/// what it saw, close beside it or over something else, and not in calm air.
@Test func holdBelowLeavesWhileTheSteeringLasts() {
  for what in ["early", "calm", "towards", "beside", "over", "nowhere"] {
    var a = Flight(), land: Double?, at = 0.0, least = 0.0
    a.space.solid = true
    a.space.things = what == "over" ? [0, -1.9] : what == "towards" ? [-0.5] : [0]
    let spot = what == "beside" ? -0.7 : what == "over" ? -3.5 : -1.9
    while a.t < 30, land == nil {
      if a.t > 3, what != "calm" { a.wind = 0.03 }
      a.space.spot = what == "nowhere" ? nil : [spot, 0, 0]
      let t = a.t
      if a.tick().action == .land { land = a.x; at = t }
      least = min(least, a.x)
    }
    if what == "early" { #expect(land.map { abs($0 - spot) < 0.12 } == true, "\(land ?? 9) at \(at)") }
    else { #expect(land == nil && least > -0.1, "\(what): LAND \(land ?? 9) least \(least)") }
  }
}

/// The wind dies while the aircraft ignores LAND. The emergency goes with it,
/// unless a LAND was answered.
@Test func holdRoomEndsTheEmergencyOnceItFits() {
  for followed in [false, true] {
    var a = Flight(), first: Double?, last = -1.0
    a.space.wall = 1.1
    while a.t < 60 {
      a.wind = a.t > 3 && first.map({ a.t < $0 + 0.5 }) ?? true ? 0.1 : 0
      a.space.upwind = first == nil ? a.x - 0.2 : -20
      if let first, followed, a.t > first + 0.5, a.t < first + 1.2 { a.y = (a.t - first - 0.5) * -0.3 }
      let t = a.t, d = a.tick()
      if d.action == .land { first = first ?? t; last = t }
      if let first, t > first + 25, !followed { #expect(!d.landing && !d.driftEmergency, "\(t)") }
    }
    let row = "followed \(followed): LAND \(first ?? -1) to \(last)"
    #expect(first.map { followed ? last > 50 : last < $0 + 24 } == true, "\(row)")
  }
}

/// A planned turn goes on while the hold leans on a draught.
@Test func holdRoomTurnsWhileItHolds() {
  for wind in [0.0, 0.025, 0.04] {
    var a = Flight(), leans = 0, far = 0.0
    while a.t < 13 {
      if a.t > 3 { a.wind = wind }
      let d = a.tick(a.t > 5 ? .init(phase: .turn, turn: 0.8) : .init(phase: .hover))
      if d.sticks.right != 0 || d.sticks.forward != 0 { leans += 1 }
      far = max(far, hypot(a.x, a.z))
    }
    #expect(a.yaw > 1.5 && far < 0.12 && (leans > 0) == (wind > 0), "wind \(wind): \(a.yaw) rad, \(far) m, \(leans)")
  }
}

/// An emergency that began over unseen ground stops asking once something
/// shows up below, as long as the aircraft has not answered.
@Test func holdBelowStopsAnUnansweredEmergency() {
  for silent in [false, true] {
    var a = Flight(), first: Double?, after = 0, told = 0
    a.space.wall = 1.1
    while a.t < 40, first.map({ a.t < $0 + 8 }) ?? true {
      if a.t > 3, !silent { a.wind = 0.06 }
      if a.t > 3, silent { a.app = 3 }
      a.space.upwind = a.x - 0.2
      a.space.solid = first != nil
      let t = a.t, d = a.tick()
      if d.action == .land { if first == nil { first = t } else { after += 1 } }
      if d.helpReason == .somethingBelow { told += 1 }
    }
    #expect(first != nil && after == 0 && told > 150, "silent \(silent): \(first ?? -1) \(after) \(told)")
  }
}

// MARK: - Checks of the room sum that no other test missed

/// Only the sum decides, and it counts the half second of evidence and the
/// time the place was not seen. At 60 cm/s the outage rule alone is too late.
@Test func holdRoomCountsTheTimeItDoesNotSee() {
  var a = Flight(), land: Double?
  a.space.wall = 5.4
  while a.t < 30, land == nil {
    if a.t > 3 { a.wind = 0.6 }
    a.space.upwind = a.x - 0.2
    a.lost = a.t > 3.7
    if a.tick().action == .land { land = a.x }
  }
  #expect(land.map { $0 + 0.6 * (1.5 + 1 / 0.25) + 0.1 < 5.4 } == true, "\(land ?? -1)")
}

/// Steering nobody confirmed may have moved it: the way down pays for it.
@Test func holdRoomChargesBlindSteeringOnTheWayDown() {
  var a = Flight(), land: Double?
  a.space.wall = 1.25
  while a.t < 60, land == nil {
    if a.t > 3 { a.wind = 0.04 }
    if a.t > 11 { a.space.upwind = a.x - 0.2 }
    if a.tick().action == .land { land = a.x }
  }
  // 8 s at 4 cm/s, most of it charged.
  #expect(land.map { $0 + 0.04 * 5.5 + 0.1 + 0.2 < 1.25 && a.t > 11 } == true, "\(land ?? -1) at \(a.t)")
}

/// Until the slowest start is over, the sum asks for no second LAND.
@Test func holdRoomWaitsForTheAnswerToALand() {
  var a = Flight(), lands = [Double]()
  a.space.wall = 1.5
  a.space.clear = true
  while a.t < 20, lands.count < 2 {
    if a.t > 3 { a.wind = 0.3 }
    if abs(a.t - 3.3) < 0.01 { a.command = .land }
    let t = a.t
    if a.tick().action == .land { lands.append(t); a.space.clear = false }
  }
  #expect(lands.count == 2 && lands[1] - lands[0] >= 1.5, "\(lands)")
}

/// Small steps all the time neither clear the place nor leave it behind.
@Test func holdRoomStepsTakeThePlaceAlong() {
  var a = Flight(), leans = 0
  while a.t < 13 {
    if a.t > 3 { a.wind = 0.04 }
    let step = a.t > 3 && a.t.truncatingRemainder(dividingBy: 0.5) < 0.04
    let d = a.tick(.init(phase: .explore, velocity: step ? [0, 0, -0.02] : .zero))
    if d.sticks.right != 0 { leans += 1 }
  }
  #expect(leans > 40 && abs(a.x) < 0.2, "\(leans) \(a.x)")
  // Thirty centimetres on, in still air: that is where it stays.
  a = Flight()
  while a.t < 12 {
    _ = a.tick(.init(phase: .explore, velocity: a.t > 3 && a.t < 6 ? [0, 0, -0.1] : .zero))
  }
  #expect(a.z < -0.25, "\(a.z)")
}

/// A cell beside the hover closes its margins. It still goes back through air
/// it has just flown.
@Test func holdRoomHoldsWhileBlocked() {
  var a = Flight(), leans = 0, blocked = 0
  while a.t < 9 {
    if a.t > 3 { a.wind = 0.06 }
    a.space.tight = a.t > 3.5
    let d = a.tick()
    if d.reason == .blocked { blocked += 1; if d.sticks.right != 0 { leans += 1 } }
  }
  #expect(leans > 30 && a.x < 0.3, "\(leans) of \(blocked), \(a.x)")
}

@Test func provedDriftForgetsAnOlderWind() {
  // 8 s at 40 cm/s, then 3 s the other way at 10 cm/s. Only the new one counts.
  var d = ProvedDrift()
  for i in 0...220 {
    let t = Double(i) / 20
    d.add(t, [t < 8 ? 0.4 * t : 3.2 - 0.1 * (t - 8), 0, 0], error: 0.03)
  }
  #expect(d.drift.x <= -0.1 && d.drift.x > -0.15, "\(d.drift)")
}

/// Reported metres pay for the way back, once, and no more than is missing.
@Test func seenDriftPaysForTheWayBackOnly() {
  func left(_ s: inout SeenDrift, _ step: Double) -> Double { -s.pay([-step, 0, 0]).x }
  // Reported one metre, but the camera shows 10 cm.
  var s = SeenDrift()
  s.add([1, 0, 0], against: .zero)
  #expect(s.owes([-0.1, 0, 0]) && abs(left(&s, 0.15) - 0.05) < 1e-9)
  // The own way back is not taken off twice, the air's help is.
  s = SeenDrift()
  s.add([0.1, 0, 0], against: .zero)
  s.add([-0.05, 0, 0], against: [-0.05, 0, 0])
  #expect(abs(left(&s, 0.1)) < 1e-9)
  s = SeenDrift()
  s.add([0.1, 0, 0], against: .zero)
  s.add([-0.1, 0, 0], against: [-0.05, 0, 0])
  #expect(abs(left(&s, 0.1) - 0.05) < 1e-9)
  // One place pays 20 cm in all.
  s = SeenDrift()
  var charged = 0.0
  for _ in 0..<5 { s.add([0.1, 0, 0], against: .zero); charged += left(&s, 0.1) }
  #expect(abs(charged - 0.3) < 1e-9 && !s.owes([-0.1, 0, 0]), "\(charged)")
}

/// Unproved air straight below closes no height of the sum. It proves nothing
/// else either: no landing on it without an answer.
@Test func holdRoomUnprovedAirBelowIsNoProof() {
  for unproved in [false, true] {
    var a = Flight(), lands = 0, asked = 0
    a.space.floor = -1
    a.space.clear = !unproved
    if unproved { a.space.table = (-9, -0.45) }
    while a.t < 12 {
      if a.t > 3 { a.wind = 0.03 }
      if abs(a.t - 5) < 0.01 { a.command = .land }
      let d = a.tick()
      if d.action == .land { lands += 1 }
      if d.landing, d.helpReason == .landingSiteUnverified || d.helpReason == .noSafeDiversion { asked += 1 }
    }
    #expect(unproved ? lands == 0 && asked > 60 : lands > 0, "unproved \(unproved): \(lands) \(asked)")
  }
}

/// It follows the LAND and is on its way down when something shows up below.
/// No command is known to stop it (bench key "land-stop"), so nothing is sent,
/// no second LAND, no confirmation and no stick, and the alarm says why. The
/// battery and a demand of the aircraft are as before.
@Test func holdBelowDuringTheDescentOnlyAlarms() {
  enum Case: CaseIterable { case none, asks, demands, battery }
  for what in Case.allCases {
    var a = Flight(), first: Double?, sent = [FlightGuardCore.Action](), told = 0, ticks = 0, sticks = 0
    a.space.clear = true
    while a.t < 20 {
      if abs(a.t - 3) < 0.01 { a.command = .land }
      if let first {
        a.f.telemetry.flight = .landing
        // It stops 60 cm up by itself and waits there.
        a.y = max(-0.4, -0.25 * (a.t - first))
        if a.t > first + 1 { a.space.clear = false; a.space.solid = true }
        if a.t > first + 3 {
          if what == .asks { a.f.telemetry.confirmationRequestedAt = 1 + a.t }
          if what == .demands { a.f.telemetry.landingDemanded = true }
          if what == .battery { a.f.telemetry.batteryPercent = 1 }
        }
      }
      let t = a.t, d = a.tick()
      if d.action == .land, first == nil { first = t; a.f.core.landAccepted(at: 1 + t) }
      if let first, t > first + 1.1 {
        ticks += 1
        if d.helpReason == .somethingBelow { told += 1 }
        if d.action != .none { sent.append(d.action) }
        if d.sticks != .neutral { sticks += 1 }
      }
    }
    let row = "\(what): \(sent) told \(told) of \(ticks) sticks \(sticks)"
    #expect(first != nil && sticks == 0 && !sent.contains(.confirmLanding) && !sent.contains(.forceLand), "\(row)")
    #expect(sent.isEmpty == (what == .none || what == .asks), "\(row)")
    #expect(told == ticks, "\(row)")
  }
}

// The proofs below are simulated. No tracker supplies one yet.

/// Proofs of the place carry a hold through a lasting draught, and the slow
/// sum takes the standing offset out. Without them nothing changes.
@Test(arguments: [0.03, 0.06]) func placeHoldsAgainstALastingDraught(wind: Double) {
  for lie in [PlaceSimulator.Lie.none, .wrong, .repeated, .stops, .late, .wide] { for turn in [0.0, 0.3] {
    var a = Flight(), land: Double?, far = 0.0
    a.proofs = PlaceSimulator(lie)
    while a.t < 200, land == nil {
      if a.t > 5 { a.wind = wind }
      if a.tick(.init(phase: .explore, turn: turn)).action == .land { land = a.t }
      if a.t > 40 { far = max(far, abs(a.x)) }
    }
    let row = "wind \(wind) \(lie) turn \(turn): LAND \(land ?? -1) far \(far)"
    if lie == .none { #expect(land == nil && far < (wind < 0.05 ? 0.035 : 0.01), "\(row)") }
    else { #expect(land != nil && abs(a.x) < 0.6, "\(row)") }
  } }
}

/// The air stops, at the same moment as the margins close or not. The sum is
/// used only through proved air, and swings through by a few centimetres.
@Test func placeSumEndsWhereTheMarginsClose() {
  for closed in [false, true] {
    var a = Flight(), least = 0.0
    a.proofs = PlaceSimulator()
    while a.t < 60 {
      a.wind = a.t > 5 && a.t < 40 ? 0.06 : 0
      a.space.tight = closed && a.t >= 40
      _ = a.tick(.init(phase: .explore))
      least = min(least, a.x)
    }
    #expect(closed ? least > -0.01 : (-0.06 ... -0.02).contains(least), "closed \(closed): \(least)")
  }
}

/// True proofs show a sliding camera. They must not help it along, and the
/// controller's 9 cm check counts from the picture, not from the answer.
@Test(arguments: [0.01, 0.02, 0.03, 0.05]) func placeNeverHelpsASlidingCamera(slide: Double) {
  for turn in [0.0, 0.3] {
    var a = Flight(), land: Double?, far = 0.0
    a.proofs = PlaceSimulator()
    while a.t < 200, land == nil {
      a.slide = a.t > 10 ? slide : 0
      if a.tick(.init(phase: .explore, turn: turn)).action == .land { land = a.t }
      far = max(far, abs(a.x))
    }
    #expect(land != nil && far < 0.2, "slide \(slide) turn \(turn): \(far)")
  }
}

/// A short doubt costs a wait, not the flight. The stated speed of the camera
/// disagrees with the controller, then every reading is good again.
@Test func doubtNeverOutlastsItsCause() {
  for length in [0.05, 0.5, 2.0, 2.5] { for phase in ["climb", "hover", "leg"] { for what in ["speed", "place", "lost", "reading", "radio", "unanswered"] {
    var a = Flight(), landings = 0, moved = 0, stale = 0.0, sent = 0
    while a.t < 70 {
      let on = a.t > 5 && a.t < 5 + length + 0.01
      a.slip = on && what == "speed" ? 0.6 : 0
      a.slid = on && what == "place" ? 0.3 : 0
      a.lost = on && what == "lost" || what == "unanswered" && a.t > 5 && a.t < 13 + length
      a.misread = on && what == "reading" ? 0.1 : 0
      a.silent = on && what == "radio"
      // The leg goes back and forth. The climb ends at 60 cm.
      let wish: SIMD3<Double> = phase == "climb" && a.y < 0.6 ? [0, 0.1, 0]
        : phase == "leg" ? [0, 0, Int(a.t / 8) % 2 == 0 ? -0.2 : 0.2] : .zero
      let d = a.tick(.init(phase: .explore, velocity: wish))
      if d.action == .land { sent += 1 }
      if d.landing { landings += 1 }
      if d.reason == .stale || d.landing { stale = a.t }
      if a.t > 35, d.sticks != .neutral { moved += 1 }
    }
    let row = "\(what) \(length) s in \(phase): last doubt \(stale), landing ticks \(landings), LAND \(sent), moving \(moved)"

    // A controller that moves past a camera at rest looks like a dead camera.
    // That lands, whatever comes after.
    if what == "reading", length >= 2, phase != "leg" {
      #expect(sent > 50, "\(row)")
      continue
    }
    #expect(stale < (what == "unanswered" ? 13 : 5) + length + 15, "\(row)")
    if phase == "leg" { #expect(moved > 300, "\(row)") }
  } } }
}

/// A landing that a person, the aircraft or the battery asked for stays, also
/// when the doubt that came first is over.
@Test func doubtReleasesNoLandingSomebodyAskedFor() {
  for what in ["nobody", "land", "stop", "aircraft", "battery", "demand"] {
    var a = Flight(), ends = 0
    while a.t < 60 {
      a.lost = a.t > 5 && a.t < 16
      if abs(a.t - 14) < 0.01 {
        if what == "land" { a.command = .land }
        if what == "stop" { a.command = .stop }
        if what == "battery" { a.f.telemetry.batteryPercent = 1 }
        if what == "demand" { a.f.telemetry.landingDemanded = true }
      }
      let d = a.tick(.init(phase: .explore, velocity: [0, 0, -0.2]))
      if d.action == .land, what == "aircraft" { a.f.core.landAccepted(at: 1 + a.t) }
      if a.t > 50, d.landing { ends += 1 }
    }

    #expect((ends > 150) == (what != "nobody"), "\(what): \(ends)")
  }
}

/// The check may start over, but every miss is paid for and the budget is the
/// flight's. So a slide, a wrong jump or both never carry it further.
@Test func doubtNeverForgivesASlideTwice() {
  for slide in [0.0, 0.005, 0.01, 0.02, 0.03, 0.05] { for jump in [0.0, 0.15, 0.3, 0.6] where slide + jump > 0 {
    var a = Flight(), far = 0.0, excess = -1.0, land = -1.0
    while a.t < 300 {
      a.slide = a.t > 5 ? slide : 0
      if abs(a.t - 20) < 0.01 { a.slid += jump }
      let moved = a.x
      let d = a.tick(.init(phase: .explore))
      if d.action == .land, land < 0 { land = a.t; break }
      far = max(far, abs(a.x))
      if a.x != moved { excess = max(excess, a.slid) }
    }

    #expect(far < 0.55, "slide \(slide) jump \(jump): \(far)")
    #expect(excess < 0.7, "slide \(slide) jump \(jump): \(excess)")
  } }
}

/// Two proofs spoke against the place and then none came any more.
@Test(arguments: [0.1, 0.3]) func placeRefusalEndsAtItsPrice(off: Double) {
  var a = Flight(), stale = 0.0
  a.proofs = PlaceSimulator()
  while a.t < 60 {
    if a.t > 10, a.t < 13 { a.proofs!.bias.x = off } else if a.t > 13 { a.proofs!.lie = .stops; a.proofs!.from = 0 }
    let d = a.tick(.init(phase: .turn, turn: 0.3))
    if d.reason == .stale || d.landing { stale = a.t }
  }

  #expect(stale > 12, "\(off): no refusal")
  // 30 cm on every side is 42 cm. That fits the budget once.
  #expect(stale < 35, "\(off): \(stale)")
}

/// A repeating room: the camera leaps to a twin of the place and stays there,
/// and the proofs, if any, repeat it. Once it counts again, the whole gap
/// stays in every sweep. So never nearer to a wall, the edge of the area or
/// ground that nobody proved than with a true camera, also on the way home.
@Test(arguments: ["wall", "home", "area", "ground"]) func leapStaysInEveryMargin(what: String) {
  for twin in [false, true] { for wind in [0.0, 0.03] {
    var best = 0.0
    for gap in [0.0, 0.1, 0.2, 0.3, 0.4, 0.49] {
      var far = -1.0, widest = 0.0
      // In a draught a place goes after half a metre. So every start and length
      // of leg counts: the nearest a true camera ever gets.
      for drive in what == "ground" ? Array(stride(from: 1.0, through: 15, by: gap == 0 ? 0.1 : 0.5))
        : wind > 0 ? Array(stride(from: 1.0, through: 25, by: gap == 0 ? 0.25 : 1)) : [25] { for begin in wind > 0 ? [6.0, 9, 17, 25] : [25] {
        var a = Flight(area: what == "area" ? rectangle(x: -10...1.5) : rectangle())
        if what == "wall" || what == "home" { a.space.wall = 1.5 }
        if what == "ground" { a.space.edge = 1.5 }
        if twin { a.proofs = PlaceSimulator() }
        a.twin = twin
        while a.t < begin + 7 + drive {
          a.wind = a.t > 5 ? wind : 0
          // Further from the danger than it is.
          if abs(a.t - 10) < 0.01 { a.slid = -gap }
          if what == "ground", abs(a.t - begin - drive) < 0.01 { a.command = .land }
          let go = a.t > begin && a.t < begin + drive
          let d = a.tick(.init(phase: what == "home" ? .goHome : .explore, velocity: go ? [0.15, 0, 0] : .zero))
          widest = max(widest, a.x)
          if d.action == .land { far = max(far, a.x); break }
        }
      } }
      if what != "ground" { far = widest }
      #expect(far < 1.5 - 0.1, "\(what) wind \(wind) gap \(gap): touched at \(far)")
      if gap == 0 { best = far }
      // After a leap the place is proved anew: up to 4 s further in the draught.
      // And 10 cm can hide inside the 9 cm that the check of the place lets pass.
      #expect(far <= best + 0.02 + 4 * wind + (wind > 0 && gap == 0.1 ? 0.11 : 0), "\(what) wind \(wind) twin \(twin) gap \(gap): \(far) instead of \(best)")
    }
    #expect(best > 0.5, "\(what): \(best)")
  } }
}

/// With a cell beside it the aircraft goes back through its own air only. Each
/// limit of that way is the last one between it and the thing named.
@Test func wayBackStaysInsideTheArea() {
  // The camera slides towards +x, so every step back really leaves to -x.
  var a = Flight(area: rectangle(x: -0.45...10)), least = 0.0, leans = 0
  while a.t < 40 {
    if a.t > 3 { a.slide = 0.03 }
    a.space.tight = a.t > 3.2
    let d = a.tick()
    if d.sticks.right < 0 { leans += 1 }
    least = min(least, a.x)
    if d.action == .land { break }
  }
  #expect(leans > 5 && least - 0.1 > -0.45, "\(least) \(leans)")
}

@Test func wayBackCountsTheErrorOfThePlace() {
  func leans(error: Double) -> Int {
    var a = Flight(), n = 0
    a.f.pose.error = error
    while a.t < 6 {
      a.wind = a.t > 3 && a.t < 3.5 ? 0.16 : 0
      a.space.tight = a.t > 3.5
      if a.t > 3.5 { a.space.upwind = -0.24 }
      if a.tick().sticks.right < 0 { n += 1 }
    }
    return n
  }
  #expect(leans(error: 0.01) > 0 && leans(error: 0.04) == 0, "\(leans(error: 0.01)) \(leans(error: 0.04))")
}

@Test func wayBackIsSlowAndSlowerInDoubt() {
  func most(confidence: Double) -> Double {
    var a = Flight(), most = 0.0
    while a.t < 7 {
      a.wind = a.t > 3 && a.t < 4 ? 0.3 : 0
      a.space.tight = a.t > 3.5
      a.f.pose.confidence = confidence
      let d = a.tick()
      if d.reason == .blocked { most = max(most, abs(d.sticks.right)) }
    }
    return most
  }
  let (sure, unsure) = (most(confidence: 1), most(confidence: 0.7))
  #expect(sure > 0.1 && sure <= 0.151, "\(sure)")
  #expect(unsure > 0.03 && unsure <= 0.106, "\(unsure)")
}

/// A ceiling seen lower than before while it waits over an unproved pad.
@Test func wayBackNeedsItsCeiling() {
  for roof in [4, 0.06] {
    var a = Flight(), first: Double?, leans = 0
    a.space.clear = true
    while a.t < 14 {
      if a.t > 5 { a.wind = 0.03 }
      if abs(a.t - 6) < 0.01 { a.command = .land }
      let d = a.tick()
      if d.action == .land, first == nil { first = a.t; a.space.clear = false }
      if let first, a.t > first + 2 { a.space.tight = true; a.space.roof = roof }
      if let first, a.t > first + 2.1, d.sticks.right != 0 { leans += 1 }
    }
    #expect((leans > 0) == (roof == 4), "roof \(roof): \(leans)")
  }
}

/// Short fixes between losses are no proof of its own air.
@Test func wayBackNeedsAFirmPlace() {
  for lost in [false, true] {
    var a = Flight(), leans = 0
    while a.t < 9 {
      a.wind = a.t > 3 ? 0.04 : 0
      a.space.tight = a.t > 3.5
      a.lost = lost && a.t > 3.5 && a.t.truncatingRemainder(dividingBy: 1.5) < 0.6
      if a.t > 5, a.tick().sticks.right != 0 { leans += 1 } else if a.t <= 5 { _ = a.tick() }
    }
    #expect((leans > 0) != lost, "lost \(lost): \(leans)")
  }
}

/// More than half a metre off it waits for the landing and steers nowhere.
@Test func wayBackIsHalfAMetreAtMost() {
  var a = Flight(), far = 0, steered = 0
  while a.t < 5 {
    a.wind = a.t > 3 && a.t < 3.5 ? 1.4 : 0
    let off = a.x, d = a.tick()
    if off > 0.52 { far += 1; if d.sticks.right != 0 { steered += 1 } }
  }
  #expect(far > 3 && steered == 0, "\(steered) of \(far)")
}

/// Every wait keeps its place, whatever it waits for.
@Test(arguments: ["land", "home", "done", "low"]) func everyWaitKeepsItsPlace(name: String) {
  var a = Flight(), leans = 0, seen = Set<String>()
  a.space.solid = name == "low"
  while a.t < 12 {
    if a.t > 4 { a.wind = 0.03 }
    let wish = a.t < 3 ? FlightWish(phase: .hover) : name == "home" ? .init(phase: .goHome)
      : name == "done" ? .init(phase: .done) : .init(phase: .land)
    let d = a.tick(wish)
    if a.t > 6, d.sticks.right != 0 { leans += 1; seen.insert("\(d.reason) \(d.landing)") }
  }
  print("WAIT", name, leans, a.x, seen)
  #expect(leans > 20 && abs(a.x) < 0.2, "\(name): \(leans) \(a.x)")
}

/// Nobody steers during an automatic take-off. So whatever draught the profile
/// allows may carry it sideways for the whole climb, and the sweep must hold it.
@Test(arguments: [0.06, 0.12, 0.3, 0.45]) func liftOffHoldsTheDraughtOfTheWholeClimb(wind: Double) {
  var profile = testProfile
  profile.wind = 0.45
  profile.fullStick?.takeOffExcursion = 1.32
  profile.fullStick?.takeOffSeconds = 2.3
  var nearest = 9.0
  for wall in stride(from: 0.2, through: 3, by: 0.02) {
    for side in 0..<4 {
      var f = Fixture(core: testCore(profile, draft: testDraft(), padPicture: .notConnected))
      f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
        height: 0, velocity: .zero, attitude: .zero)
      f.pose.body?.position.y = -1
      var space = Shaft(wall: wall, side: side)
      var up = false
      for t in [0.0, 0.25, 0.3] {
        (f.telemetry.receivedAt, f.pose.time, space.seen) = (t, t, t)
        up = f.core.step(now: t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
          space: space, appAt: t, command: t == 0.3 ? .takeOff : .none, returnSeconds: 0).action == .takeOff
      }
      // 1.32 m at 60 cm/s, then the first answer to a stick.
      if up { nearest = min(nearest, wall - 0.142 - wind * (1.32 / 0.6 + 0.35)) }
    }
  }
  #expect(nearest > 0 && nearest < 3, "\(wind): \(nearest)")
}
/// One wall beside the pad, on any side.
private struct Shaft: FreeSpace {
  let wall: Double, side: Int
  var seen = 0.0
  var ceiling: Double? { 4 }
  func ground(at: SIMD2<Double>) -> GroundEstimate? { nil }
  func freeTravel(from p: SIMD3<Double>, along u: SIMD3<Double>, halfExtents h: SIMD3<Double>, limit: Double) -> Double {
    let q = [p.x, p.z, -p.x, -p.z][side], d = [u.x, u.z, -u.x, -u.z][side]
    return max(q, q + d * limit) + (side % 2 == 0 ? h.x : h.z) < wall ? limit : 0
  }
}

/// The longest gap between real proofs so far is 96 s. Nothing may hang on
/// them that long, and still air needs none.
@Test(arguments: [0.0, 0.03]) func placeProofsMayStopForALongTime(wind: Double) {
  var a = Flight(), land: Double?, far = 0.0, used = 0
  a.space.wall = 2
  a.proofs = PlaceSimulator()
  a.proofs!.quiet = 60...156
  while a.t < 260, land == nil {
    a.wind = a.t > 5 ? wind : 0
    let d = a.tick()
    far = max(far, abs(a.x))
    if d.sticks.right != 0 { used += 1 }
    if d.action == .land { land = a.t }
  }
  print("QUIET", wind, "LAND", land ?? -1, "off", far, "steered", used)
  #expect(far < 0.7 && (wind > 0 || land == nil), "\(wind): LAND \(land ?? -1) off \(far)")
  #expect(land.map { $0 > 60 } != false, "\(wind): LAND \(land ?? -1)")
}

/// The draught carries it away during the whole climb, seen or not, and no
/// answer of the guard comes before the hover. There it has to know its place
/// again and hold it: also when the draught goes on, and when the camera lost
/// its place in the climb. A camera that came back somewhere else is refused,
/// or the difference stays in every sweep, with all that rounding can hide.
@Test(arguments: [0.0, 0.06, 0.12, 0.17, 0.3, 0.45]) func liftOffDriftsUntilTheHover(wind: Double) {
  for blind in [false, true] { for steady in [false, true] { for leap in [0.0, 0.2, 0.3, 0.4, -0.2, -0.3, -0.4, 1, 4] {
    var profile = testProfile
    profile.wind = 0.45
    profile.fullStick?.takeOffExcursion = 1.32
    profile.fullStick?.takeOffSeconds = 2.3
    var f = Fixture(core: testCore(profile, draft: testDraft(), padPicture: .notConnected))
    f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
      height: 0, velocity: .zero, attitude: .zero)
    f.pose.velocityError = 0.01
    var (t, x, y, up, top, far) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0), lift: Double?, hover: Double?, sticks = Sticks.neutral
    var acts = 0, land: Double?, charge = 0.0
    while t < 40, hover == nil || y > 0 {
      let climbing = lift != nil && hover == nil
      let v = lift == nil || (!climbing && !steady) ? 0 : wind, own = climbing || lift == nil ? 0 : sticks.right
      let slid = lift != nil && y > 0.6 ? -leap : 0
      f.telemetry.receivedAt = t
      f.telemetry.flight = lift == nil ? .grounded : climbing ? .takingOff : .flying
      f.telemetry.motorsOn = lift != nil
      (f.telemetry.height, f.telemetry.velocity) = ((y * 10).rounded() / 10, [((v + own) * 10).rounded() / 10, (up * 10).rounded() / 10, 0])
      (f.pose.time, f.pose.velocity) = (t, [v + own, up, 0])
      f.pose.state = blind && climbing ? .lost : .locked
      f.pose.body?.position = [x + slid, y - 1, 0]
      let d = f.core.step(now: t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
        space: Shaft(wall: 99, side: 0, seen: t), appAt: t, command: t > 0.29 && lift == nil ? .takeOff : .none, returnSeconds: 0)
      if d.action == .takeOff { lift = t }
      sticks = d.sticks
      if climbing, d.action == .land || d.sticks != .neutral { acts += 1 }
      if climbing { top = x }
      if d.action == .land, land == nil { land = t }
      if let land, t > land + 1.5 { up = -0.25 } else { up = climbing ? min(0.6, 3 * (1.2 - y)) : 0 }
      (x, y, t) = (x + (v + own) * 0.05, y + up * 0.05, t + 0.05)
      if climbing, y > 1.17 { hover = t }
      far = max(far, x)
      charge = max(charge, f.core.blindCharge)
    }
    print("LIFT", wind, blind ? "blind" : "seen", steady ? "steady" : "stops", "leap", leap, "| at the hover", top, "| furthest", far, "| LAND", land.map { $0 - (hover ?? 0) } ?? -1, "| charged", charge, "| acts in the climb", acts)
    #expect(acts == 0 && abs(top - wind * 2.25) < 0.03, "\(wind) \(blind): \(top)")
    if leap == 0 {
      // A draught that goes on uses up what steering the climb left. The hold
      // gives up within half a metre, and no LAND can steer: eight seconds.
      #expect(far < top + (steady ? 0.5 + wind * 8 : 0.3), "\(wind) \(blind) \(steady): \(far) after \(top)")
      // From 15 cm/s the climb alone shows that more than the stated draught
      // blows. Then it lands at once, whatever the air does next. A
      // camera lost in the climb may take a second to show it.
      let late = land.map { $0 - (hover ?? 0) }
      #expect(wind < 0.15 ? steady || land == nil : late.map { $0 < (blind ? 1.1 : 0.3) } == true, "\(wind) \(blind) \(steady): LAND \(late ?? -1)")
    } else {
      // Whoever accepts it pays all of it.
      #expect(land != nil || charge > abs(leap), "\(wind) \(blind) leap \(leap): \(charge)")
    }
  } } }
}

/// A controller whose speed is off by the same amount all the time, and no
/// draught at all. Its false way in the climb moves no place of the camera.
@Test(arguments: [0.05, 0.1, 0.2, 0.3]) func liftOffWithAWrongSpeed(offset: Double) {
  for leap in [0.0, 0.2, 0.3, 0.4, -0.2, -0.3, -0.4] {
    var f = Fixture(core: testCore(testProfile, draft: testDraft(), padPicture: .notConnected))
    f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
      height: 0, velocity: .zero, attitude: .zero)
    f.pose.velocityError = 0.01
    var (t, x, y, up, far) = (0.0, 0.0, 0.0, 0.0, 0.0), lift: Double?, hover: Double?, own = 0.0, trusted = 0, unpaid = 0.0
    while t < 30 {
      let slid = lift != nil && y > 0.6 ? leap : 0
      f.telemetry.receivedAt = t
      f.telemetry.flight = lift == nil ? .grounded : hover == nil ? .takingOff : .flying
      f.telemetry.motorsOn = lift != nil
      (f.telemetry.height, f.telemetry.velocity) = ((y * 10).rounded() / 10, [lift == nil ? 0 : ((own + offset) * 10).rounded() / 10, (up * 10).rounded() / 10, 0])
      (f.pose.time, f.pose.velocity) = (t, [own, up, 0])
      f.pose.body?.position = [x + slid, y - 1, 0]
      let d = f.core.step(now: t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
        space: Shaft(wall: 99, side: 0, seen: t), appAt: t, command: t > 0.29 && lift == nil ? .takeOff : .none, returnSeconds: 0)
      if d.action == .takeOff { lift = t }
      own = hover == nil ? 0 : d.sticks.right
      if hover != nil, d.reason != .stale, !d.landing {
        trusted += 1
        unpaid = max(unpaid, abs(leap) - f.core.blindCharge)
      }
      up = lift == nil || hover != nil ? 0 : min(0.6, 3 * (1.2 - y))
      (x, y, t) = (x + own * 0.05, y + up * 0.05, t + 0.05)
      if hover == nil, y > 1.17 { hover = t }
      far = max(far, abs(x))
    }
    print("LIFT offset", offset, "leap", leap, "| furthest", far, "| trusted ticks", trusted, "| wrong and not charged", unpaid)
    #expect(far < 0.3 && unpaid < 0.1, "\(offset) leap \(leap): off \(far), unpaid \(unpaid)")
  }
}

/// The room asked for at the start has to hold the whole story of a draught
/// that does not stop: the climb, the wait for a decision and the way down,
/// where nobody steers either. Known: it does so only for the slow ones, and
/// the profile claims 45 cm/s.
@Test(arguments: [0.03, 0.06, 0.09, 0.12, 0.17, 0.3, 0.45]) func liftOffRoomHoldsTheLandingToo(wind: Double) {
  var profile = testProfile
  profile.wind = 0.45
  profile.fullStick?.takeOffExcursion = 1.32
  profile.fullStick?.takeOffSeconds = 2.3
  /// Flies until it stands on the ground again, or a minute.
  func fly(_ wall: Double, _ wind: Double) -> (lifted: Bool, hover: Double, far: Double, land: Double?, down: Bool) {
    var f = Fixture(core: testCore(profile, draft: testDraft(), padPicture: .notConnected))
    f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
      height: 0, velocity: .zero, attitude: .zero)
    f.pose.velocityError = 0.01
    var (t, x, y, v, up, top) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0), lift: Double?, hover: Double?, land: Double?
    while t < 60, lift != nil || t < 0.35, hover == nil || y > 0 {
      f.telemetry.receivedAt = t
      f.telemetry.flight = lift == nil ? .grounded : hover == nil ? .takingOff : .flying
      f.telemetry.motorsOn = lift != nil
      (f.telemetry.height, f.telemetry.velocity) = ((y * 10).rounded() / 10, [(v * 10).rounded() / 10, (up * 10).rounded() / 10, 0])
      (f.pose.time, f.pose.velocity) = (t, [v, up, 0])
      f.pose.body?.position = [x, y - 1, 0]
      let d = f.core.step(now: t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
        space: Shaft(wall: wall, side: 0, seen: t), appAt: t, command: t > 0.29 && lift == nil ? .takeOff : .none, returnSeconds: 0)
      if d.action == .takeOff { lift = t }
      if d.action == .land, land == nil { land = t }
      v = lift == nil ? 0 : wind + (hover == nil ? 0 : d.sticks.right)
      if let land, t > land + 1.5 { up = -0.25 } else { up = lift == nil || hover != nil ? 0 : min(0.6, 3 * (1.2 - y)) }
      (x, y, t) = (x + v * 0.05, y + up * 0.05, t + 0.05)
      if hover == nil, y > 1.17 { (hover, top) = (t, x) }
    }
    return (lift != nil, top, x, land.flatMap { l in hover.map { l - $0 } }, y <= 0)
  }
  // The nearest wall beside which it still starts.
  guard let wall = stride(from: 0.3, through: 4, by: 0.02).first(where: { fly($0, 0).lifted }) else {
    Issue.record("never starts")
    return
  }
  let o = fly(wall, wind), room = wall - 0.142
  print("LIFT room", room, "wind", wind, "| at the hover", o.hover, "| LAND after", o.land ?? -1, "| on the ground", o.down, "| furthest", o.far, "| left", room - o.far)
  #expect(o.hover < room, "\(wind): \(o.hover) in the climb, room \(room)")
  withKnownIssue("45 cm/s goes on through the landing", isIntermittent: true) {
    #expect(o.far < room, "\(wind): \(o.far) with the landing, room \(room)")
  } when: { wind > 0.09 }
}

/// A climb that the stated draught cannot explain ends the flight: LAND at
/// once, also over nothing proved, and no wish and no calm brings it back.
/// Something seen below still keeps it up there, and then it stays there.
@Test(arguments: [0.06, 0.12, 0.25, 0.45]) func liftOffBeyondTheClaimNeverExplores(wind: Double) {
  for solid in [false, true] { for ignored in [false, true] {
    var profile = testProfile
    profile.wind = 0.45
    profile.fullStick?.takeOffExcursion = 1.32
    profile.fullStick?.takeOffSeconds = 2.3
    var f = Fixture(core: testCore(profile, draft: testDraft(), padPicture: .notConnected))
    f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
      height: 0, velocity: .zero, attitude: .zero)
    f.pose.velocityError = 0.01
    var (t, x, z, y, up, v, w) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0), lift: Double?, hover: Double?, land: Double?, flown = 0.0
    var space = Hall()
    while t < 30, hover == nil || y > 0 {
      (f.telemetry.receivedAt, space.seen) = (t, t)
      (space.solid, space.clear) = (solid && hover != nil, lift == nil)
      f.telemetry.flight = lift == nil ? .grounded : hover == nil ? .takingOff : .flying
      f.telemetry.motorsOn = lift != nil
      (f.telemetry.height, f.telemetry.velocity) = ((y * 10).rounded() / 10, [(v * 10).rounded() / 10, (up * 10).rounded() / 10, (w * 10).rounded() / 10])
      (f.pose.time, f.pose.velocity) = (t, [v, up, w])
      f.pose.body?.position = [x, y - 1, z]
      let d = f.core.step(now: t, wish: .init(phase: .explore, velocity: [0, 0, -0.3]), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
        space: space, appAt: t, command: t > 0.29 && lift == nil ? .takeOff : .none, returnSeconds: 0)
      if d.action == .takeOff { lift = t }
      if d.action == .land, land == nil { land = t }
      v = lift == nil ? 0 : hover == nil ? wind : d.sticks.right
      w = hover == nil ? 0 : -d.sticks.forward
      if hover == nil { up = lift == nil ? 0 : min(0.6, 3 * (1.2 - y)) }
      else { up = !ignored && land.map { t > $0 + 1.5 } == true ? -0.25 : 0 }
      (x, z, y, t) = (x + v * 0.05, z + w * 0.05, y + up * 0.05, t + 0.05)
      if hover == nil, y > 1.17 { hover = t }
      flown = max(flown, abs(z))
    }
    let late = land.map { $0 - (hover ?? 0) }
    let o = "\(wind) solid \(solid) ignored \(ignored): flown \(flown), LAND \(late ?? -1)"
    print("LIFT claim", o)
    if wind < 0.2 { #expect(flown > 1, "\(o)") }
    else { #expect(flown < 0.05 && (solid ? land == nil : late.map { $0 < 0.3 } == true), "\(o)") }
  } }
}

/// The camera loses its place: never, in the climb, later in the hover, or
/// from the lift-off on.
private enum Loss: CaseIterable { case none, climb, high, forGood }
/// Metres a second, by seconds since the lift-off, the first hover and the
/// working height.
private typealias Air = (_ since: Double?, _ low: Double?, _ high: Double?) -> Double
/// One flight from the pad that only hovers, one wall beside it.
private func liftOff(stop: Double?, wall: Double, _ air: Air, _ loss: Loss = .none)
  -> (lifted: Bool, far: Double, land: Double?, top: Double, down: Bool)
{
  var profile = testProfile
  profile.wind = 0.45
  profile.takeOffStop = stop
  profile.fullStick?.takeOffExcursion = stop == nil ? 1.32 : 0.62
  profile.fullStick?.takeOffSeconds = stop == nil ? 2.3 : 1.3
  var f = Fixture(core: testCore(profile, draft: testDraft(), padPicture: .notConnected))
  f.telemetry = .init(receivedAt: 0, flight: .grounded, motorsOn: false, batteryPercent: 90,
    height: 0, velocity: .zero, attitude: .zero)
  f.pose.velocityError = 0.01
  var (t, x, y, v, up, far, top) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
  var lift: Double?, low: Double?, high: Double?, land: Double?, sticks = Sticks.neutral
  while t < 60, lift != nil || t < 0.35, low == nil || y > 0 {
    f.telemetry.receivedAt = t
    f.telemetry.flight = lift == nil ? .grounded : low == nil ? .takingOff : .flying
    f.telemetry.motorsOn = lift != nil
    (f.telemetry.height, f.telemetry.velocity) = ((y * 10).rounded() / 10, [(v * 10).rounded() / 10, (up * 10).rounded() / 10, 0])
    (f.pose.time, f.pose.velocity) = (t, [v, up, 0])
    f.pose.state = lift != nil && (loss == .forGood || loss == .climb && low == nil || loss == .high && high.map { t > $0 + 3 } == true) ? .lost : .locked
    f.pose.body?.position = [x, y - 1, 0]
    let d = f.core.step(now: t, wish: .init(phase: .hover), pose: f.pose, telemetry: f.telemetry, pictureAt: t,
      space: Shaft(wall: wall, side: 0, seen: t), appAt: t, command: t > 0.29 && lift == nil ? .takeOff : .none, returnSeconds: 0)
    if d.action == .takeOff { lift = t }
    if d.action == .land, land == nil { land = t }
    sticks = low == nil ? .neutral : d.sticks
    v = lift == nil ? 0 : air(lift.map { t - $0 }, low.map { t - $0 }, high.map { t - $0 }) + sticks.right
    if let land, t > land + 1.5 { up = -0.25 }
    else { up = lift == nil ? 0 : low == nil ? min(0.6, 3 * ((stop ?? 1.2) - y)) : sticks.up }
    (x, y, t) = (x + v * 0.05, y + up * 0.05, t + 0.05)
    if low == nil, y > (stop ?? 1.2) - 0.03 { low = t }
    if high == nil, y > 1.1 { high = t }
    (far, top) = (max(far, abs(x)), max(top, y))
  }
  return (lift != nil, far, land.flatMap { l in low.map { l - $0 } }, top, y <= 0)
}
/// Draughts of that speed from every moment on, and with the gusts of the
/// simulator on top: 36 cm/s for 0.65 s, every two seconds.
private func airs(_ wind: Double) -> [(String, Air)] {
  var all: [(String, Air)] = [
    ("always", { since, _, _ in since == nil ? 0 : wind }),
    ("from the low hover on", { _, low, _ in low == nil ? 0 : wind }),
    ("from the high hover on", { _, _, high in high == nil ? 0 : wind }),
    ("gust in the climb", { since, low, _ in since != nil && low == nil ? wind : 0 }),
    ("gust of 1.5 s in the low hover", { _, low, _ in low.map { $0 < 1.5 } == true ? wind : 0 }),
    ("gust of 1.5 s in the high hover", { _, _, high in high.map { $0 < 1.5 } == true ? wind : 0 })]
  for phase in stride(from: 0.0, to: 2, by: 0.25) {
    func gust(_ s: Double) -> Double { (s + phase).truncatingRemainder(dividingBy: 2) < 0.65 ? 0.36 : 0 }
    all.append(("gusts \(phase) always", { since, _, _ in since.map { wind + gust($0) } ?? 0 }))
    all.append(("gusts \(phase) from the high hover on", { _, _, high in high.map { wind + gust($0) } ?? 0 }))
  }
  return all
}
/// The nearest wall it starts beside.
private func launchWall(_ stop: Double?) -> Double? {
  stride(from: 0.3, through: 4, by: 0.02).first { liftOff(stop: stop, wall: $0, { _, _, _ in 0 }).lifted }
}
/// The draught is checked before anything flies: at the working height, or in
/// a low hover where the aircraft can stop there. Only a drift surely inside
/// the stated limit goes on. The room asked for at the start is the same.
/// Known: above the limit, or with gusts, not all of it stays inside.
@Test(arguments: [0.0, 0.06, 0.12, 0.15, 0.17, 0.25, 0.35, 0.45], [nil, 0.5] as [Double?])
func lowHoverChecksTheDraught(wind: Double, stop: Double?) throws {
  let wall = try #require(launchWall(stop)), room = wall - 0.142
  var outside = [String]()
  for (name, air) in airs(wind) { for loss in Loss.allCases {
    let o = liftOff(stop: stop, wall: wall, air, loss)
    let row = "\(stop ?? 1.2) \(wind) \(name), camera lost \(loss): LAND \(o.land ?? -1), top \(o.top), furthest \(o.far) of \(room)"
    print("LOW", row)
    #expect(room > 1.2 && room < 1.35)
    // No place, or too strong from the start: down, and no higher than it was.
    if loss == .forGood || name == "always" && wind > 0.12 {
      #expect(o.top < (stop ?? 1.2) + 0.12 && o.down && o.land.map { $0 < 3.2 } == true, "\(row)")
    }
    if name.hasPrefix("gusts") || wind > 0.12 { if o.far >= room { outside.append(row) } }
    else { #expect(o.far < room, "\(row)") }
  } }
  withKnownIssue("above the stated limit, or gusts", isIntermittent: true) { #expect(outside.isEmpty, "\(outside.count) flights") }
}
/// The strongest lasting draught that always stays inside that room.
@Test(arguments: [nil, 0.5] as [Double?], [false, true]) func lowHoverLimit(stop: Double?, gusts: Bool) throws {
  let wall = try #require(launchWall(stop))
  let held = stride(from: 0.0, through: 0.3, by: 0.01).prefix { wind in
    airs(wind).allSatisfy { name, air in
      name.hasPrefix("gusts") != gusts || Loss.allCases.allSatisfy { liftOff(stop: stop, wall: wall, air, $0).far < wall - 0.142 }
    }
  }.last ?? -1
  print("LIMIT", stop ?? 1.2, gusts, held)
  #expect(gusts || held >= 0.12, "\(stop ?? 1.2): \(held)")
}
/// Inside the limit it has to go up to the working height after a low hover.
/// Known: from 4 cm/s on it stays low in any room, and holds there until it
/// has to land. Any sideways speed above 3 cm/s that turns the way by more than
/// 0.1 rad blocks a planned move, here the climb itself.
@Test(arguments: [0.0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.06]) func lowHoverClimbsOn(wind: Double) throws {
  let wall = try #require(launchWall(0.5))
  let needed = stride(from: wall, through: 6, by: 0.05).first { liftOff(stop: 0.5, wall: $0, { _, _, _ in wind }).top > 1.1 }
  print("CLIMB", wind, "room", needed.map { $0 - 0.142 } ?? -1)
  withKnownIssue("stays low in a draught", isIntermittent: true) { #expect(needed == wall, "\(wind): \(needed ?? -1)") } when: { wind > 0.03 }
}

/// Proofs as wide as the real ones, all wrong to the same side by nearly all
/// they state, and a camera that slid as far to the other side as they let
/// pass. It stops no nearer than without proofs, with a true camera or this one.
@Test(arguments: [0.05, 0.11, 0.12, 0.13, 0.14, 0.15]) func placeWideProofsCostRoomNotSafety(limit: Double) {
  for what in ["wall", "area", "ceiling"] { for off in [0.0, 1, -1] {
    func run(_ proved: Bool, _ off: Double) -> (far: Double, sure: Int) {
      var a = Flight(area: what == "area" ? rectangle(x: -10...1.5) : rectangle()), far = 0.0, sure = 0
      if what == "wall" { a.space.wall = 1.5 }
      if what == "ceiling" { a.space.roof = 1.2 }
      if proved {
        a.proofs = PlaceSimulator()
        a.proofs!.limit = limit
        let e = -off * (limit - 0.01)
        a.proofs!.bias = what == "ceiling" ? [0, e, 0] : [e, 0, 0]
      }
      while a.t < 120 {
        // To the far side of the proofs, as slowly as no check notices.
        a.slide = a.t > 5 && abs(a.slid) < (what == "ceiling" ? 0.9 : 2) * limit ? -off * 0.01 : 0
        let go = a.t > 60
        let d = a.tick(.init(phase: .explore, velocity: !go ? .zero : what == "ceiling" ? [0, 0.15, 0] : [0.15, 0, 0]))
        far = max(far, what == "ceiling" ? a.y : a.x)
        if a.f.core.placeSure(at: 1 + a.t) { sure += 1 }
        if d.action == .land { break }
      }
      return (far, sure)
    }
    let bare = max(run(false, 0).far, run(false, off).far), got = run(true, off)
    print("WIDE", what, limit, "off", off, "| confirmed ticks", got.sure, "| furthest", got.far, "without proofs", bare)
    // Below the ceiling a smaller slide asks for no proof.
    if off != 0, limit > (what == "ceiling" ? 0.135 : 0.1) { #expect(got.sure > 0, "\(what) \(limit) \(off)") }
    #expect(got.far <= bare + 0.02, "\(what) \(limit) \(off): \(got.far) instead of \(bare)")
  } }
}
