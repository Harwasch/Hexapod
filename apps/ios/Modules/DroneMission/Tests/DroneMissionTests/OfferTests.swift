import DroneKit
import DroneMission
import Foundation
import Testing

private let h = SIMD3<Double>(0.14, 0.06, 0.14)
private let step = 0.32

/// Two rooms of 4 by 3 m with a wall between them, and a doorway of one or more cells through it.
/// The cells say where the middle of the drone fits.
private struct House: MissionMap {
  var step: Double { 0.32 }
  var cells = [MissionCell]()
  init(doorway: Int = 3, upper: Double = 2, door: Bool = true, wide: Bool = true) {
    func add(_ x: Int, _ z: Int, _ top: Double) {
      cells.append(MissionCell(x: x, z: z, lower: 0.5, upper: top, roof: true, coverage: 0,
        batteryPercent: 0.2, travelPercent: 3))
    }
    for z in 0..<8 {
      for x in 0..<9 {
        add(x, z, 2)
        add(x + 9 + doorway, z, upper)
      }
    }
    // It fits in a narrow doorway, but not with everything the guard keeps around it.
    if door {
      for x in 9..<(9 + doorway) {
        cells.append(MissionCell(x: x, z: 4, lower: 0.5, upper: 2, roof: true, coverage: 0,
          batteryPercent: 0.2, travelPercent: 3, station: wide ? 0.5...2 : nil))
      }
    }
  }
}

/// The first room, up to its walls.
private let room = press(AreaProposal(id: "room", name: "Room", source: .spin,
  outline: [[-0.6, -0.6], [3.4, -0.6], [3.4, 3.2], [-0.6, 3.2]], error: 0.05))

private func mission(scan: [Area] = [room], avoid: [Area] = [], height: Double = 2.6) -> Mission {
  Mission(scan: scan, mayFly: [room], avoid: avoid, heightLimit: height)
}

private func rectangle(_ id: String, _ x: ClosedRange<Double>, _ z: ClosedRange<Double>,
  _ source: AreaProposal.Source = .drawn) -> AreaProposal
{
  AreaProposal(id: id, name: id, source: source, outline: [
    [x.lowerBound, z.lowerBound], [x.upperBound, z.lowerBound],
    [x.upperBound, z.upperBound], [x.lowerBound, z.upperBound]], error: 0.05)
}

/// What an in-flight look at the map ends in: a question or nothing.
private func ask(_ map: House, _ m: Mission, property: [AreaProposal] = [])
  -> (guide: MissionGuide, areas: [FoundArea])
{
  var cutter = AreaDiscovery(), events = MissionEvents()
  var guide = MissionGuide(mission: m, halfExtents: h, property: property)
  let areas = cutter.discover(map, mission: m, halfExtents: h)
  guide.update(phase: .flying, areas: areas, batteryPercent: 90, now: 1)
  for event in events.changes(areas, mission: m, now: 1, batteryPercent: 90) {
    guide.observe(event, now: 1, online: false)
  }
  return (guide, areas)
}

@Test func windAddsToWhatADoorwayMustLeaveFree() {
  func clearance(_ wind: Double, simulated: Bool = true) -> Double {
    var p = profile
    p.simulated = simulated
    p.wind = wind
    return p.clearance
  }
  // A real drone never counts on still air, whatever its profile says.
  #expect(clearance(0) < 0.3 && clearance(0.45) > 0.55)
  #expect(clearance(0, simulated: false) == clearance(0.45))
  var blind = profile
  blind.fullStick = nil
  #expect(blind.clearance == .infinity)
}

private func add(_ m: Mission, _ area: AreaProposal) -> Mission {
  let area = press(area)
  return Mission(scan: m.scan + [area], mayFly: m.mayFly + [area], avoid: m.avoid,
    heightLimit: m.heightLimit, order: m.order)
}

@Test(arguments: [1, 2, 3, 4]) func aRoomPastADoorwayIsOffered(doorway: Int) throws {
  let map = House(doorway: doorway)
  let q = try #require(ask(map, mission()).guide.question)
  // The way there and back counts once, however many cells the room has.
  #expect(q.target.batteryPercent > 3 + 60 * 0.2 && q.target.batteryPercent < 3 + 80 * 0.2)
  let next = add(mission(), q.target.area)
  // From the middle of one room to the far side of the other, always whole inside one outline.
  let box = SIMD3(0.4, 0.25, 0.4)
  let z = 4.5 * step
  for x in stride(from: 1.0, through: Double(17 + doorway) * step, by: 0.05) {
    #expect(next.allows(from: [x, 1.2, z], to: [x + 0.05, 1.2, z], halfExtents: box))
  }
  // And only there: not into the wall beside the doorway, past the room, or above the limit.
  let wall = (9 + Double(doorway) / 2) * step
  for p: SIMD3<Double> in [[wall, 1.2, 0], [wall + 4.5, 1.2, z], [5, 1.2, 4.2], [5, 1.2, -1.5],
    [5, 2.5, z], [-1, 1.2, z]] {
    #expect(!next.allows(p, halfExtents: box))
  }
  #expect(!mission().allows([5, 1.2, z], halfExtents: box))
}

@Test func piecesOfOneRoomPayTheWayOnce() {
  var map = House(door: false)
  // One room around something the drone can't fly over, so that it comes in pieces.
  map.cells.removeAll { $0.x > 8 || $0.x == 4 && $0.z == 4 }
  var cutter = AreaDiscovery()
  let pieces = cutter.discover(map)
  #expect(pieces.count > 1)
  #expect(abs(pieces.map(\.batteryPercent).reduce(0, +) - (71 * 0.2 + 3)) < 1e-9)
}

@Test func onlyGroundTheDroneCanReachIsOffered() {
  // Seen through a window: there is no way into it.
  let apart = ask(House(door: false), mission())
  #expect(apart.areas.count == 1 && apart.guide.question == nil)
  // Or through a doorway too narrow to stop in. It is kept apart to be named after landing.
  for map in [House(door: false), House(wide: false)] {
    var cutter = AreaDiscovery()
    #expect(cutter.discover(map, mission: mission(), halfExtents: h).count == 1)
    #expect(cutter.closed.count == 1 && cutter.closed[0].area.outline.allSatisfy { $0.x > 3.1 })
    #expect(ask(map, mission()).guide.question == nil)
  }
  var cutter = AreaDiscovery()
  #expect(cutter.discover(House(), mission: mission(), halfExtents: h).count == 2)
  #expect(cutter.closed.isEmpty)
  // The room the scan already covers isn't news, and a glimpse of a few cells isn't yet.
  var glimpse = House()
  glimpse.cells.removeAll { $0.x > 11 }
  #expect(ask(glimpse, mission()).guide.question == nil)
}

@Test func noQuestionCrossesALineOrALimit() throws {
  let open = try #require(ask(House(), mission()).guide.question).target.area
  // An exclusion inside the new room, one over its edge, one all around it, and one in the doorway.
  for hole in [rectangle("a", 5...5.2, 1...1.2), rectangle("b", 7...9, 1...2),
    rectangle("c", 4...12, -3...6), rectangle("d", 3.5...3.7, 1.2...1.6)] {
    let m = mission(avoid: [press(hole)])
    #expect(!m.canPropose(open, halfExtents: h))
    #expect(ask(House(), m).guide.question == nil)
  }
  #expect(ask(House(), mission(avoid: [press(rectangle("far", 20...21, 0...1))])).guide.question != nil)
  // A property line through the room, whether the mission scans up to it or the phone just holds it.
  let line = rectangle("lot", -2...6, -2...5, .parcel)
  #expect(!mission(scan: [room, press(line)]).canPropose(open, halfExtents: h))
  #expect(ask(House(), mission(scan: [room, press(line)])).guide.question == nil)
  #expect(!mission().canPropose(open, halfExtents: h, property: [line]))
  #expect(ask(House(), mission(), property: [line]).guide.question == nil)
  #expect(ask(House(), mission(), property: [rectangle("lot", -4...12, -4...8, .parcel)])
    .guide.question != nil)
  // Under a low limit nothing of it is left, and no outline ever ends above the limit.
  #expect(open.ceiling! <= 2.6)
  #expect(ask(House(), mission(height: 1)).guide.question == nil)
  let tall = AreaProposal(id: "tall", name: "Tall", source: .found, outline: open.outline,
    error: open.error, floor: open.floor, ceiling: 2.7)
  #expect(!mission().canPropose(tall, halfExtents: h))
}

@Test func aSecondLookOffersOnlyWhatIsStillNew() throws {
  var cutter = AreaDiscovery()
  var first = House()
  first.cells.removeAll { $0.x > 15 }
  let before = cutter.discover(first, mission: mission(), halfExtents: h)
  let area = try #require(before.first { mission().canPropose($0.area, halfExtents: h) }).area
  let next = add(mission(), area)
  // The rest of the room is another area. It never comes under the name someone said yes to.
  let after = cutter.discover(House(), mission: next, halfExtents: h)
  let rest = try #require(after.first { next.canPropose($0.area, halfExtents: h) })
  #expect(rest.id != area.id && Set(after.map(\.id)).count == after.count)
}

private struct Open: FreeSpace {
  var ceiling: Double? { 50 }
  func freeTravel(from: SIMD3<Double>, along: SIMD3<Double>, halfExtents: SIMD3<Double>,
    limit: Double) -> Double { limit }
}

private let profile = DroneProfile(model: "Simulated", simulated: true, halfExtents: h,
  lens: Lens(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true), gimbalRange: -1...1,
  fullStick: StickCalibration(right: 1, up: 1, forward: 1, turn: 1, braking: 0.6, takeOffExcursion: 1.2),
  flightSeconds: 600)

/// The guard itself, in open air, so that only the outlines hold the drone.
private struct Pilot {
  var core: FlightGuardCore
  var at = SIMD3<Double>(1.5, 0, 1.44), time = 0.0, moving = SIMD3<Double>.zero
  let controls = MissionControls(aircraftCeiling: 10, legalCeiling: 10, tieError: 0)
  init(_ m: Mission) throws {
    core = FlightGuardCore(profile: profile, controls: controls)
    let draft = Mission(scan: m.scan.map { Area($0.proposal) }, mayFly: m.mayFly.map { Area($0.proposal) },
      avoid: m.avoid.map { Area($0.proposal) }, heightLimit: m.heightLimit)
    try #require(press(draft) != nil)
    _ = step([0, 0, 0], .grounded)
    time = 0.3
    _ = step([0, 0, 0], .grounded)
    time = 0.35
    let start = step([0, 0, 0], .grounded, .takeOff)
    #expect(start.action == .takeOff)
    for _ in 0..<40 {
      time += 0.05
      at.y = min(1.2, at.y + 0.05)
      _ = step([0, 0, 0])
    }
  }
  mutating func press(_ draft: Mission) -> Mission? {
    time += 0.01
    guard let shown = core.previewMission(draft, at: time) else { return nil }
    time += 0.01
    return core.confirmByPersonPress(shown, current: draft, using: controls, at: time)
  }
  mutating func step(_ v: SIMD3<Double>, _ flight: Telemetry.Flight = .flying,
    _ command: FlightGuardCore.OperatorCommand = .none) -> FlightGuardCore.Decision
  {
    core.step(now: time, wish: FlightWish(phase: .explore, velocity: v),
      pose: PoseEstimate(time: time, state: .locked, body: Pose(position: at, rotation: [0, 0, 0, 1]),
        velocity: moving, error: 0.01, confidence: 1),
      telemetry: Telemetry(receivedAt: time, flight: flight, motorsOn: flight == .flying,
        batteryPercent: 90, height: at.y, velocity: moving, attitude: .zero),
      pictureAt: time, space: Open(), appAt: time, command: command, returnSeconds: 0)
  }
  /// Fly toward a point for as long as the guard lets it, slowly.
  mutating func fly(toward end: SIMD3<Double>) -> SIMD3<Double> {
    var still = 0
    for _ in 0..<3000 where still < 20 {
      let d = end - at
      let left = (d * d).sum().squareRoot()
      if left < 0.02 { break }
      time += 0.05
      let result = step(d / left * min(0.4, left))
      if result.landing { break }
      moving = SIMD3(result.sticks.right, result.sticks.up, -result.sticks.forward)
      still = moving == .zero ? still + 1 : 0
      at += moving * 0.05
    }
    moving = .zero
    time += 0.05
    _ = step(.zero)
    return at
  }
}

@Test func theGuardFliesThereAfterAYesAndNowhereElse() throws {
  let area = try #require(ask(House(), mission()).guide.question).target.area
  let beyond = SIMD3<Double>(5.5, 1.2, 1.44)
  var before = try Pilot(mission())
  let stopped = before.fly(toward: beyond).x
  #expect(stopped > 2 && stopped < 3.1)
  var p = try Pilot(mission())
  let held = try #require(p.core.mission)
  // Shown but not pressed: nothing opens.
  p.time += 0.01
  let ticket = p.core.previewMission(held.proposingAddition(area), at: p.time)
  #expect(ticket != nil && p.core.mission == held)
  var shown = p
  #expect(shown.fly(toward: beyond).x < 3.1)
  let given = p.press(held.proposingAddition(area))
  #expect(given?.mayFly.count == 2)
  let there = p.fly(toward: beyond)
  #expect(abs(there.x - 5.5) < 0.05)
  var side = p, on = p, up = p
  #expect(side.fly(toward: [5.5, 1.2, 9]).z < 3.4)
  #expect(on.fly(toward: [20, 1.2, 1.44]).x < 7.5)
  #expect(up.fly(toward: [5.5, 9, 1.44]).y < 2.6)
}

/// What the guide never offers, pressed all the same.
@Test func theGuardHoldsTheLinesOfAForcedArea() throws {
  let forced = rectangle("forced", 1...12, -0.6...3.2, .found)
  let wall = press(rectangle("wall", 5...5.4, -2...5))
  let lot = press(rectangle("lot", -2...6, -2...5, .parcel))
  for (m, limit) in [(mission(avoid: [wall]), 5.0), (mission(scan: [room, lot]), 6.0)] {
    #expect(!m.canPropose(forced, halfExtents: h))
    var p = try Pilot(m)
    // The guard takes any outline a person presses. Its own lines hold inside every one of them.
    let pressed = p.press(try #require(p.core.mission).proposingAddition(forced))
    #expect(pressed != nil)
    let end = p.fly(toward: [10, 1.2, 1.3]).x
    #expect(end > 3.5 && end < limit - 0.2)
  }
  var high = try Pilot(mission())
  let held = try #require(high.core.mission)
  let draft = held.proposingAddition(forced)
  let raised = Mission(scan: draft.scan, mayFly: draft.mayFly, heightLimit: 9)
  #expect(high.press(raised) == nil && high.core.mission == held)
  let pressed = high.press(draft)
  #expect(pressed != nil)
  let top = high.fly(toward: [1.5, 8, 1.44]).y
  #expect(top > 1.5 && top < 2.5)
}
