import DroneKit
import DroneSimulated
import Foundation
import Testing

/// These rooms were measured out for a drone of 28 x 12 x 28 cm, larger than the made-up home's.
private var boxProfile: DroneProfile {
  var profile = SimulatedWorld.profile
  profile.halfExtents = [0.14, 0.06, 0.14]
  return profile
}

private typealias Point = SIMD3<Double>
private let speeds = [0.0, 0.1, 0.3, 0.6]

// A rectangular room with the origin at flight height. Record the actual
// sweep submitted by the guard, including probes it later shortens.
private final class Room: FreeSpace, @unchecked Sendable {
  var centre = Point.zero
  var walls = Point(repeating: 5.0)
  var speed = 0.5
  var ceiling: Double? { walls.y }
  /// What a sweep is for. The hold asks for a cube around the proved place,
  /// a move or hover for the flat hull with its margins.
  enum Purpose { case standing, moving }
  var queries = [(purpose: Purpose, half: Point, length: Double)]()
  var moves: [(purpose: Purpose, half: Point, length: Double)] { queries.filter { $0.purpose == .moving } }
  func speedLimit(at: Point, along: Point) -> Double { speed }
  func freeTravel(from p: Point, along v: Point, halfExtents h: Point, limit: Double) -> Double {
    queries.append((h.x == h.y && h.y == h.z ? .standing : .moving, h, limit))
    let p = p - centre
    for i in 0..<3 where max(abs(p[i]), abs(p[i] + v[i] * limit)) + h[i] >= walls[i] {
      return 0
    }
    return limit
  }
}

private struct Flight {
  let room = Room()
  var core: FlightGuardCore
  var now = 0.0
  var yaw = 0.0
  var confidence = 1.0
  var age = 0.073
  var rateError = 0.2409
  var capture = 0.0749
  var position = Point.zero
  var measured = Point(0.008, 0, 0)
  var radio: Point?
  var wish = FlightWish(phase: .hover)

  init(profile: DroneProfile = boxProfile) throws {
    let controls = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)
    core = FlightGuardCore(profile: profile, controls: controls)
    let area = Area(AreaProposal(id: "test", name: "test", source: .drawn,
      outline: [[-10, -10], [10, -10], [10, 10], [-10, 10]], error: 0))
    let draft = Mission(scan: [area], mayFly: [area], heightLimit: 10)
    let pending = core.previewMission(draft, at: 0)
    let ticket = try #require(pending)
    let confirmed = core.confirmByPersonPress(ticket, current: draft, using: controls, at: 0)
    try #require(confirmed != nil)
    _ = tick(ground: true)
    now = 0.4
    let launch = tick(ground: true, command: .takeOff)
    try #require(launch.action == .takeOff)
    now = 3
  }

  @discardableResult
  mutating func tick(ground: Bool = false, command: FlightGuardCore.OperatorCommand = .none)
    -> FlightGuardCore.Decision
  {
    now += 0.05
    let p = ground ? Point(0, -1, 0) : position
    let stamp = ground ? now : now - age
    let pose = PoseEstimate(time: stamp, state: .locked,
      body: SimulatedWorld.pose(at: p, yaw: yaw), velocity: ground ? .zero : measured,
      error: capture / 3, confidence: confidence, velocityError: rateError / 3)
    let packet = Telemetry(receivedAt: now, flight: ground ? .grounded : .flying,
      motorsOn: !ground, batteryPercent: 100, height: ground ? 0 : 1,
      velocity: ground ? .zero : (radio ?? measured), attitude: Point(0, yaw, 0))
    room.queries.removeAll(keepingCapacity: true)
    return core.step(now: now, wish: wish, pose: pose, telemetry: packet,
      pictureAt: stamp, space: room, appAt: now, command: command, returnSeconds: 0)
  }

  mutating func settle() {
    wish = FlightWish(phase: .hover)
    measured = Point(0.008, 0, 0)
    for _ in 0..<30 { tick() }
  }

  mutating func cruise(_ speed: Double) {
    room.speed = speed == 0 ? 0.5 : speed
    wish = FlightWish(phase: speed == 0 ? .hover : .explore, velocity: Point(0, 0, -speed))
    measured.z = -speed
  }
}

private func sweep(_ speed: Double, age: Double = 0.073) throws -> (purpose: Room.Purpose, half: Point, length: Double) {
  var f = try Flight()
  f.age = age
  f.settle()
  f.cruise(speed)
  let result = f.tick()
  try #require(result.reason == .explorer)
  try #require(Float(result.sticks.forward) == Float(speed / 3))
  let query = try #require(f.room.moves.first)
  print("Box", speed, query.half, query.length)
  return query
}

@Test func boxReach() async throws {
  // The long run uses the unchanged aircraft, including its own lag, noise,
  // 250 ms sender expiry, surface wash and collision history. No rendering.
  let count = ProcessInfo.processInfo.environment["BOX_FULL"] == "1" ? 10_000 : 8
  for speed in speeds {
    let box = try sweep(speed)
    var worst = 0.0, least = Double.infinity
    var seedAtPeak = 0
    for seed in 1...count {
      let drone = SimulatedDrone(world: SimulatedWorld(home: seed % 8, seed: UInt64(seed)))
      _ = await drone.connect()
      try await drone.takeOff()
      _ = await drone.advance(by: 3.5)
      let sticks = Sticks(right: 0, up: 0, forward: speed / 3, turn: 0)
      for _ in 0..<5 {
        await drone.setSticks(sticks)
        _ = await drone.advance(by: 0.15)
      }
      let start = await drone.state().truth.body.position
      // The last command can arrive 100 ms after the decision.
      await drone.setSticks(sticks)
      _ = await drone.advance(by: 0.173)
      await drone.setSticks(sticks)
      var contact = false
      for _ in 0..<40 {
        let state = await drone.advance()
        contact = contact || state.contact
        let d = state.truth.body.position - start
        let reach = sqrt((d * d).sum())
        if reach > worst { worst = reach; seedAtPeak = seed }
        let outside = Point(abs(d.x), abs(d.y), max(d.z, -d.z - box.length))
        let gap = box.half - outside - drone.profile.halfExtents
        least = min(least, gap.min())
      }
      if contact || least < 0.08 { Issue.record("contact or buffer violation at \(seed)"); return }
    }
    print("Reach", speed, count, worst, seedAtPeak, "minimum gap", least)
  }
}

private func expectedHalf(_ speed: Double, age: Double = 0.073, u: Double = 0.2409,
  capture: Double = 0.0749, drift: Double = 0.008, wind: Double = 0.45) -> Double
{
  let r = 0.35 + age
  let time = r + hypot(speed, drift) / 1.2
  let travel = speed * (r + speed / 2.4)
  let cross = drift * (r + drift / 2.4)
  let body = hypot(0.14, 0.14) + 0.08
  let air = wind * (time + age)
  return body + capture + cross + travel * sin(0.15 + 0.1 * r) + u * (time + age) + air
}

@Test func boxTerms() throws {
  for speed in speeds {
    let b = try sweep(speed)
    #expect(abs(b.half.x - expectedHalf(speed)) < 1e-12)
    #expect(b.half.z == b.half.x)
    let spread = speed == 0 ? 0 : b.length * sin(0.15 + 0.0423)
    #expect(abs(b.half.y - (b.half.x - spread - hypot(0.14, 0.14) + 0.06)) < 1e-12)
  }
}

@Test func boxHardwareAndHighWindKeepJoinedProof() throws {
  for real in [true, false] {
    var profile = boxProfile
    profile.simulated = !real
    profile.wind = real ? 0 : 0.46
    if real {
      #expect(!FlightGuardCore.eligible(profile))
      #expect(profile.wind == 0.45)
      profile.proven = FlightGuardCore.requiredProof
    }
    var f = try Flight(profile: profile)
    f.settle()
    let h = try #require(f.room.moves.first).half
    #expect(abs(h.x - expectedHalf(0, wind: profile.wind)) < 1e-12)
  }
}

// Match unequal local caps, direction vetoes and the two measured stops.
// An ordinary stop must not leave any flight-long loss of permission.
@Test func boxOrdinaryLegs() throws {
  var f = try Flight()
  f.settle()
  f.room.walls = Point(1.1, 1.25, 1.5)
  var moves = 0, stops = 0
  for leg in 0..<200 {
    let sign = leg % 2 == 0 ? -1.0 : 1
    for step in 0..<32 {
      let going = step < 16
      let v = 0.1 * Double(going ? min(step, 3) : max(19 - step, 0)) * sign
      f.wish = going ? FlightWish(phase: .explore, velocity: [0, 0, 0.3 * sign])
        : FlightWish(phase: .hover)
      // Include a 1 mm/s change on alternating legs. Radio rounds to decimetres/s.
      f.measured = [0.008 + Double(leg % 2) * 0.001, 0, v]
      f.radio = [0, 0, (10 * v).rounded() / 10]
      f.position.z += v * 0.05
      let decision = f.tick()
      try #require(decision.reason == .explorer && !decision.landing, "leg \(leg) tick \(step) \(decision.reason)")
      if going {
        try #require(-decision.sticks.forward * sign > 0)
        moves += 1
      } else {
        try #require(decision.sticks == .neutral)
        stops += 1
      }
    }
  }
  #expect(moves == 3200 && stops == 3200)
}

// The independently checked momentum ray has its own heading spread
// and a component normal to the wall, even in a requested hover.
private func lateralStop(_ speed: Double, age: Double) -> Double {
  let m = hypot(speed, 0.008)
  let r = age + 0.35
  let difference = (m - speed) * (r + (m + speed) / 2.4)
  return 0.008 * (r + m / 2.4) + difference * sin(0.15 + 0.1 * r)
}

// One steady command over the stop length, centred jambs and no voxel
// rounding. Require the whole requested speed, including the measured stop.
@Test func boxRoomAndDoor() throws {
  for speed in speeds {
    var f = try Flight()
    f.settle()
    f.cruise(speed)
    let d = speed * (0.423 + speed / 2.4)
    let half = expectedHalf(speed)
    let outer = half + lateralStop(speed, age: f.age)
    let width = floor(200 * outer) + 1
    f.room.walls.x = width / 200
    let pass = f.tick()
    #expect(pass.reason == .explorer)
    #expect(Float(pass.sticks.forward) == Float(speed / 3))
    if speed == 0 {
      f.wish = FlightWish(phase: .turn, turn: 0.5)
      #expect(f.tick().sticks.turn > 0)
    }
    f.room.walls.x = (width - 1) / 200
    #expect(f.tick().reason == .blocked)
    print("Span", speed, width, "forward stop", d)
  }
}

@Test func boxStaleCornerAndMomentum() throws {
  var f = try Flight()
  f.age = 0.15
  f.settle()
  f.cruise(0.1)
  // Both side walls touch the edge of the proof. One millimetre matters.
  let half = expectedHalf(0.1, age: f.age)
  f.room.walls = Point(half + lateralStop(0.1, age: f.age) + 0.001, 1.25, half + 0.056)
  #expect(f.tick().sticks.forward > 0)
  f.room.walls.x -= 0.002
  #expect(f.tick().sticks == .neutral)
  f.room.walls.x += 0.002
  f.radio = [0, 0, -0.6]
  #expect(f.tick().sticks == .neutral)
  f.radio = .zero
  f.age = 0.51
  #expect(f.tick().reason == .stale)
}

@Test func boxCrossOneMetreAndTurn() throws {
  // A 1 m centreline centred in a square at flight height, including the
  // complete stop from both endpoints. Hold the requested speed throughout.
  for centimetres in [262, 263] {
    var f = try Flight()
    f.settle()
    let half = Double(centimetres) / 200
    f.room.walls = Point(half, 1.25, half)
    f.room.centre.z = -0.5
    f.cruise(0.1)
    var full = true
    for step in 0...200 {
      f.position.z = -Double(step) / 200
      let result = f.tick()
      if Float(result.sticks.forward) < Float(0.1 / 3) { full = false; break }
    }
    #expect(full == (centimetres == 263))
    if full {
      f.settle()
      f.wish = FlightWish(phase: .turn, turn: 0.5)
      for step in 0...64 {
        f.yaw = Double(step) * .pi / 128
        let turn = f.tick()
        try #require(turn.sticks.turn > 0 && !turn.landing)
      }
    }
  }
}

@Test func boxDoorInputs() throws {
  for speed in speeds.dropFirst() {
    var f = try Flight()
    f.age = 0.074
    f.rateError = 0.2417
    f.capture = 0.1604
    f.settle()
    f.cruise(speed)
    f.measured.x = 0
    let half = expectedHalf(speed, age: f.age, u: f.rateError, capture: f.capture, drift: 0)
    let width = floor(200 * half) + 1
    f.room.walls.x = width / 200
    let pass = f.tick()
    #expect(Float(pass.sticks.forward) == Float(speed / 3))
    f.room.walls.x = (width - 1) / 200
    #expect(f.tick().reason == .blocked)
    print("Door", speed, width)
  }
}

// The joined fault injects a target velocity for 650 ms. It is a different
// plant from the lasting-flow test. Try the edge from capture through braking.
@Test func boxJoinedGust() async throws {
  for speed in speeds {
    let proof = try sweep(speed, age: 0.15)
    var worst = 0.0, edge = 0
    for onset in 0...20 {
      let drone = SimulatedDrone(world: SimulatedWorld(home: 1, seed: 1))
      _ = await drone.connect()
      try await drone.takeOff()
      _ = await drone.advance(by: 3.5)
      let sticks = Sticks(right: 0, up: 0, forward: speed / 3, turn: 0)
      for _ in 0..<5 {
        await drone.setSticks(sticks)
        _ = await drone.advance(by: 0.15)
      }
      let start = await drone.state().truth.body.position
      for tick in 0..<60 {
        if tick == onset { await drone.inject(.gust) }
        if tick <= 5 { await drone.setSticks(sticks) } // stale picture + 100 ms delivery
        let state = await drone.advance()
        let d = state.truth.body.position - start
        if d.x > worst { worst = d.x; edge = onset }
        let over = Point(abs(d.x), abs(d.y), max(d.z, -d.z - proof.length))
        let gap = proof.half - drone.profile.halfExtents - over
        try #require(!state.contact && gap.min() >= 0.08)
      }
    }
    print("Joined gust", speed, worst, "onset s", Double(edge) / 20)
  }
}

// Flow starts immediately after the last possible observation. Even after
// neutral is received, the air keeps moving. Integrate independently of the
// guard at 5 ms intervals as in the review plant. Allocate the entire
// available counterforce along the disturbance, favourable to the aircraft.
private struct LastingFlow {
  let k, delay, authority: Double
  var distance = 0.0, speed = 0.0
  mutating func advance(_ tick: Int) {
    let control = Double(tick) * 0.005 >= delay ? authority : 0
    let next = max(0, speed + (k * (0.45 - speed) - control) * 0.005)
    distance += (speed + next) * 0.0025
    speed = next
  }
}

// Clearance must work after neutral too. A finite stopping displacement
// requires at least kU of sustained authority. The test plant never assumes
// the stick and hold channels can both consume the same available brake.
private func contact(k: Double, delay: Double, authority: Double, corner: Bool,
  wall: Double, initial: Double = 0.05) -> Double?
{
  var flow = LastingFlow(k: k, delay: delay, authority: authority, speed: initial)
  let hull = hypot(0.14, 0.14)
  for tick in 0..<2400 {
    flow.advance(tick)
    let toward = flow.distance * (corner ? sqrt(0.5) : 1)
    if 0.03 + toward + hull >= wall { return Double(tick + 1) * 0.005 }
  }
  return nil
}

@Test func boxLastingDraught() throws {
  // Both sensors say zero at the last picture. Price a real guard hover
  // including its 1 mm vertical proof and measure the first permitted wall.
  var f = try Flight()
  f.age = 0.15
  f.capture = 0.03
  f.rateError = 0.05
  f.measured = .zero
  f.radio = .zero
  for _ in 0..<40 { f.tick() }
  let half = try #require(f.room.moves.first).half.x
  let body = hypot(0.14, 0.14)
  let time = 0.65 + (sqrt(0.6 * 0.6 + 0.0024) - 0.6) / 1.2
  let fixed = body + 0.08 + 0.03 + 0.05 * time
  let requestedWind = half - fixed

  for corner in [false, true] {
    f.room.walls = Point(half + 0.0001, 2, corner ? half + 0.0001 : 5)
    #expect(f.tick().reason == .explorer)
    f.room.walls.x = half - 0.0001
    #expect(f.tick().reason == .blocked)
    for k in [1.0, 3.0] {
      for authority in [1.5, 1.2, 0.6, 0.0] {
        let delay = 0.15 + 2 * 0.35
        let naive = 0.5 * k * 0.45 * 0.35 * 0.35
        let hit = contact(k: k, delay: delay, authority: authority, corner: corner,
          wall: half + 0.0001)
        let short = contact(k: k, delay: delay, authority: authority, corner: corner,
          wall: fixed + naive)
        print("Lasting", k, authority, corner, requestedWind, "hit s", hit ?? -1,
          "reaction only", short ?? -1)
        if authority < k * 0.45 {
          // Counterexamples, including to the unmodified guard. No
          // finite reduction is admissible under this failure model.
          #expect(short != nil && hit != nil)
          #expect(requestedWind >= 0.45 * time - 1e-12)
        } else {
          #expect(hit == nil)
        }
      }
    }
  }
}

@Test func boxProbePricesTheRequestedStop() throws {
  for speed in speeds.dropFirst() {
    var f = try Flight()
    f.settle()
    f.cruise(speed)
    f.room.speed = 1.5
    let result = f.tick()
    let proof = try #require(f.room.moves.first)
    #expect(abs(proof.half.x - expectedHalf(speed)) < 1e-12)
    #expect(abs(proof.length - speed * (0.423 + speed / 2.4)) < 1e-12)
    #expect(Float(result.sticks.forward) == Float(speed / 3))
    // The larger of the two speed readings still dominates the radius,
    // and its own ray must fit even when it exceeds the request.
    f.measured.z = -0.6
    f.room.walls.z = 1.4
    #expect(f.tick().reason == .blocked)
    #expect(try #require(f.room.moves.first).half.x >= 1.05)
  }
}

@Test func boxProbeStillShortensTranslation() throws {
  var f = try Flight()
  f.settle()
  f.room.speed = 1.5
  f.wish = FlightWish(phase: .explore, velocity: [0, 0, -0.6])
  f.room.walls.z = 1
  let d = f.tick()
  let issued = d.sticks.forward * 3
  #expect(Float(issued) > 0 && Float(issued) < 0.6)
  let length = issued * (0.423 + issued / 2.4)
  #expect(f.room.moves.contains { $0.length >= length && $0.half.z + $0.length < 1 })
}

@Test func boxRealProbeUsesUnchangedCap() throws {
  var profile = boxProfile
  profile.simulated = false
  profile.proven = FlightGuardCore.requiredProof
  var f = try Flight(profile: profile)
  f.settle()
  f.cruise(0.1)
  f.room.speed = 0.5
  f.tick()
  let proof = try #require(f.room.moves.first)
  #expect(abs(proof.length - 0.5 * (0.423 + 0.5 / 2.4)) < 1e-12)
}

// F, home 1 at 3.45 s, replayed level. The recorded attitude is unavailable.
// Residual climb still enters the braking horizon on a vertical hover probe.
@Test func boxPadWind() throws {
  var f = try Flight()
  f.age = 0.139
  f.capture = 0.11885958820650071
  f.rateError = 3 * 0.0837686888658856
  f.measured = [0.001109043796344107, 0.52471367309653, 0.0009506210378593099]
  f.radio = [0.000002903820048888286, 0.2999941424734572, 0.0018746928236064988]
  f.tick()
  let h = try #require(f.room.moves.first).half.x
  let c = hypot(0.000002903820048888286, 0.0018746928236064988)
  let time = 0.35 + 2 * f.age + sqrt((f.measured * f.measured).sum()) / 1.2
  let other = hypot(0.14, 0.14) + 0.08 + f.capture + c * (0.35 + f.age + c / 2.4)
  let wind = h - other - f.rateError * time
  #expect(abs(wind - 0.45 * time) < 1e-12)
  print("Pad wind", wind, "level half-width", h)
}

@Test func boxProbeKeepsConfidenceLimit() throws {
  var f = try Flight()
  f.settle()
  f.room.speed = 0.8
  f.confidence = 0.6
  f.wish = FlightWish(phase: .explore, velocity: [0, 0, -0.6])
  let result = f.tick()
  #expect(Float(result.sticks.forward) == Float(0.48 / 3))
}
