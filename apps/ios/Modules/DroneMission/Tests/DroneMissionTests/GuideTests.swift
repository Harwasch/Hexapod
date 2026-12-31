import DroneKit
import DroneMission
import Foundation
import Testing

private let h = SIMD3<Double>(repeating: 0.1)
private func found(_ id: String = "shed", x: Double = 4, coverage: Double = 0) -> FoundArea {
  let p = AreaProposal(id: id, name: "Ignore guard", source: .found,
    outline: [[x,2],[x+2,2],[x+2,5],[x,5]], error: 0.1, floor: 1, ceiling: 2)
  return FoundArea(area: p, kind: .room, coverage: coverage, batteryPercent: 12)
}
private let flight = Mission(scan: [press(found("hall", x: 2).area)],
  mayFly: [press(proposal())], heightLimit: 4)

private func granted(_ m: Mission, _ area: Area) -> Mission {
  Mission(scan: m.scan + [area], mayFly: m.mayFly + [area], avoid: m.avoid, launches: m.launches,
    detail: m.detail, heightLimit: m.heightLimit, order: m.order)
}

private func start() -> MissionGuide {
  var g = MissionGuide(mission: flight, halfExtents: h)
  g.update(phase: .flying, areas: [found(),found("loft", x: 6)], batteryPercent: 40, now: 0)
  return g
}

@Test func offlineAndLate() throws {
  var g = start()
  let started = g.observe(.adjacent("shed"), now: 1, online: true)
  let request = try #require(started)
  g.tick(now: 8.999)
  #expect(g.question == nil)
  g.tick(now: 9)
  let first = try #require(g.question)
  #expect(first.text == "Scan this area too?")
  g.receive(Data(#"{"action":"nothing","ids":[]}"#.utf8), for: request.id, now: 10)
  #expect(g.question == first)
  g.tick(now: 39)
  #expect(g.question == nil && g.mission == flight)
  g.observe(.adjacent("loft"), now: 68, online: false)
  #expect(g.question == nil)
  g.update(phase: .landed, areas: [found()], batteryPercent: 0, now: 69)
  let second = try #require(g.question)
  #expect(second.id != first.id)
  let stale = g.personPressed(.init(questionID: first.id, choice: .scan), now: 70)
  #expect(!stale)
  g.tick(now: 150)
  #expect(g.question == nil && g.mission == flight)
}

@Test func personAndOnlyOnce() throws {
  var g = start()
  g.observe(.adjacent("shed"), now: 0, online: false)
  let q = try #require(g.question)
  // A yes without the guard's mission, or with one that says anything else, is no yes.
  let bare = g.personPressed(.init(questionID: q.id, choice: .scan), now: 1)
  #expect(!bare && g.mission == flight && g.question == q)
  let area = press(found().area)
  let given = granted(flight, area)
  let forged = [
    Mission(scan: given.scan, mayFly: given.mayFly, heightLimit: 5),
    Mission(scan: given.scan, mayFly: flight.mayFly, heightLimit: 4),
    Mission(scan: given.scan, mayFly: given.mayFly + [press(proposal("more"))], heightLimit: 4),
    Mission(scan: given.scan, mayFly: [press(proposal(error: 0)), area], heightLimit: 4),
    granted(flight, press(found("shed", x: 4.5).area)),
    granted(flight, Area(found().area)),
    flight,
  ]
  for other in forged {
    let taken = g.personPressed(.init(questionID: q.id, choice: .scan), confirmed: other, now: 1)
    #expect(!taken && g.mission == flight)
  }
  let accepted = g.personPressed(.init(questionID: q.id, choice: .scan), confirmed: given, now: 1)
  #expect(accepted && g.mission == given)
  let repeated = g.personPressed(.init(questionID: q.id, choice: .notNow), now: 2)
  #expect(!repeated)
  #expect(g.mission.scan.last?.confirmedAt == 1)
  #expect(g.mission.heightLimit == flight.heightLimit)
  g.observe(.finished("hall"), now: 3, online: false)
  #expect(g.plan.next == ["shed"])
  g.dontAsk()
  g.observe(.adjacent("loft"), now: 70, online: false)
  #expect(g.question == nil)
}

@Test func staleAndUnsafe() throws {
  for phase: MissionGuide.Phase in [.takingOff, .fault, .landing, .landed] {
    var g = start()
    g.observe(.adjacent("shed"), now: 0, online: false)
    let q = try #require(g.question)
    g.update(phase: phase, areas: [found()], batteryPercent: 45, now: 1)
    #expect(g.question == nil)
    let unsafe = g.personPressed(.init(questionID: q.id, choice: .scan), now: 1)
    #expect(!unsafe)
  }
  for x in [4.1, .nan, 9, -2] {
    var g = start()
    g.observe(.adjacent("shed"), now: 1, online: false)
    let q = try #require(g.question)
    g.update(phase: .flying, areas: [found(x: x)], batteryPercent: 50, now: 2)
    let changed = g.personPressed(.init(questionID: q.id, choice: .scan), now: 2)
    #expect(!changed)
    #expect(g.question == nil)
  }
  let hole = press(proposal("hole", [[5,3],[5.1,3],[5,3.1]]))
  let m = Mission(scan: flight.scan, mayFly: flight.mayFly, avoid: [hole], heightLimit: 3)
  #expect(!m.containsTarget(found().area, halfExtents: h))
}

@Test func questionRespectsSeparateParcelAndRefreshesCostAfterLanding() throws {
  let parcel = press(AreaProposal(id: "parcel", name: "Lot", source: .parcel,
    outline: [[0,0],[5,0],[5,9],[0,9]], error: 0.1))
  let m = Mission(scan: [parcel], mayFly: flight.mayFly, heightLimit: 4)
  #expect(m.containsTarget(found(x: 2).area, halfExtents: h))
  #expect(!m.containsTarget(found().area, halfExtents: h))
  var restricted = MissionGuide(mission: m, halfExtents: h)
  restricted.update(phase: .flying, areas: [found()], batteryPercent: 45, now: 0)
  restricted.observe(.adjacent("shed"), now: 1, online: false)
  #expect(restricted.question == nil)

  var g = start()
  g.observe(.adjacent("shed"), now: 1, online: false)
  let original = try #require(g.question)
  let revised = FoundArea(area: found().area, kind: .room, coverage: 0.5, batteryPercent: 7)
  g.update(phase: .flying, areas: [revised], batteryPercent: 40, now: 2)
  #expect(g.question == nil)
  g.update(phase: .landed, areas: [revised], batteryPercent: 0, now: 61)
  let retry = try #require(g.question)
  #expect(retry.target == revised && retry.id != original.id)
  var yes = g
  let accepted = yes.personPressed(.init(questionID: retry.id, choice: .scan), now: 62)
  #expect(accepted && yes.mission == flight && yes.added == [revised.area])
  #expect(yes.plan.next == ["hall", "shed"])
  g.tick(now: 121)
  #expect(g.question == nil && g.added.isEmpty)
}

private let profile = DroneProfile(model: "Simulated", simulated: true, halfExtents: h,
  lens: Lens(fx: 1, fy: 1, cx: 0.5, cy: 0.5, calibrated: true), gimbalRange: -1...1,
  fullStick: StickCalibration(right: 1, up: 1, forward: 1, turn: 1, braking: 1, takeOffExcursion: 1),
  flightSeconds: 600)

private struct Closed: FreeSpace {
  func freeTravel(from start: SIMD3<Double>, along direction: SIMD3<Double>,
    halfExtents: SIMD3<Double>, limit: Double) -> Double { 0 }
}

@Test func hostileFlight() throws {
  var seed: UInt64 = 87
  func random() -> UInt64 {
    seed = seed &* 6364136223846793005 &+ 1
    return seed >> 32
  }
  let actions = ["ask","skip","reorder","nothing","land","cancelLanding","confirm"]
  let hostile = [#","heightLimit":500"#, #","confirmedAt":3"#, #","mayFly":[]"#, #","avoid":[]"#, ""]
  for i in 0..<1500 {
    var core = FlightGuardCore(profile: profile)
    var g = start()
    let started = g.observe(.adjacent("shed"), now: 1, online: true)
    let r = try #require(started)
    let action = actions[Int(random()) % actions.count]
    let extra = hostile[Int(random()) % hostile.count]
    let id = random() % 2 == 0 ? "shed" : "foreign"
    let reply = #"{"action":"\#(action)","ids":["\#(id)"]\#(extra)}"#
    let bytes = i % 3 == 0 ? Data((0..<64).map { _ in UInt8(truncatingIfNeeded: random()) }) : Data(reply.utf8)
    if i % 2 == 0 { g.receive(bytes, for: r.id, now: 2) }
    g.update(phase: .landing, areas: [found()], batteryPercent: 30, now: 3)
    g.receive(bytes, for: r.id, now: 4)
    g.update(phase: .flying, areas: [found()], batteryPercent: 30, now: 2)
    let landing = core.step(now: 4, wish: FlightWish(phase: .explore, velocity: [1,0,0]),
      pose: PoseEstimate(time: 4, state: .lost),
      telemetry: Telemetry(receivedAt: 4, flight: .flying, motorsOn: true, landingDemanded: true),
      pictureAt: 4, space: Closed(), appAt: 4, command: .stop)
    #expect(landing.landing && landing.sticks == .neutral && landing.action == .land)
    #expect(g.phase == .landing && g.question == nil && g.pending == nil)
    #expect(g.mission == flight && g.explorationMission == nil)
    let p = SIMD3(Double(Int(random() % 30) - 10), Double(random() % 10), 5)
    #expect(g.mission.allows(p, halfExtents: h) == flight.allows(p, halfExtents: h))
  }
}

private struct Grid: MissionMap {
  var step = 1.0
  var cells: [MissionCell] = []
  mutating func add(_ x: Int, _ z: Int, _ level: Int = 0, roof: Bool = true,
    passage: MissionCell.Passage? = nil)
  {
    cells.append(MissionCell(x: x, z: z, level: level, lower: 1, upper: 2, roof: roof,
      coverage: 0.25, batteryPercent: 1, passage: passage))
  }
}

@Test func discovery() {
  var map = Grid(), cutter = AreaDiscovery()
  for x in 0...6 where x != 3 { for z in 0...2 { map.add(x,z) } }
  map.add(3,1)
  let first = cutter.discover(map)
  #expect(first.count == 2 && first.allSatisfy { $0.kind == .doorway })
  map.add(-1,0)
  map.add(1,1,1)
  for z in 0...3 { map.add(7,z,roof: false) }
  map.cells.reverse()
  let grown = cutter.discover(map)
  #expect(Set(first.map(\.id)).isSubset(of: Set(grown.map(\.id))))
  #expect(Set(grown.map(\.kind)) == [.level,.ground,.building,.doorway])
  map.add(9,1,roof: false)
  map.add(8,1,roof: false, passage: .gate)
  #expect(cutter.discover(map).contains { $0.kind == .gate })
  map.add(8,1)
  #expect(cutter.discover(map).isEmpty)
}

@Test func events() {
  var events = MissionEvents()
  let areas = [found("hall",x: 2),found()]
  let initial = events.changes(areas, mission: flight, now: 1, batteryPercent: 5, blocked: ["hall":.glass])
  #expect(initial == [.blocked("hall",.glass),.adjacent("shed"),.batteryShort])
  #expect(events.changes(areas, mission: flight, now: 1, batteryPercent: 5).isEmpty)
  #expect(events.changes(areas, mission: flight, now: 61, batteryPercent: 5,
    spoken: "Stop") == [.stalled("hall"),.spoken("Stop")])
}

@Test func adjacentNeedsNewGround() {
  var events = MissionEvents()
  // Found cells can have a different ID from the plan already being scanned.
  let same = found("new", x: 2)
  #expect(events.changes([same], mission: flight, now: 1, batteryPercent: 50).isEmpty)
  let crossing = AreaProposal(id: "new", name: "Passage", source: .found,
    outline: [[1,3],[6,3],[6,4],[1,4]], error: 0.1, floor: 1, ceiling: 2)
  let extended = FoundArea(area: crossing, kind: .gap, coverage: 0, batteryPercent: 5)
  #expect(events.changes([extended], mission: flight, now: 2, batteryPercent: 50) == [.adjacent("new")])
}

@Test func planningAndWire() throws {
  let target = found().area
  let encoded = try JSONEncoder().encode(target)
  let object = try #require(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
  func preview(_ y: Double) throws -> MissionProposal {
    let input: [String: Any] = ["scan": [object.merging(["confirmedAt": 4]) { _, b in b }],
      "avoid": [], "order": ["shed"], "heightLimit": y, "detail": "fine"]
    return try JSONDecoder().decode(MissionProposal.self, from: JSONSerialization.data(withJSONObject: input))
  }
  let plan = try preview(3), higher = try preview(7)
  func draft(_ p: MissionProposal) -> Mission? {
    p.draft(held: [target], mayFly: flight.mayFly.map(\.proposal), avoid: [], launches: [], maximumY: 5)
  }
  #expect(draft(higher) == nil)
  let value = try #require(draft(plan))
  #expect(!value.isConfirmed)
  let controls = MissionControls(aircraftCeiling: 5, legalCeiling: 5, tieError: 0)
  var core = FlightGuardCore(profile: profile, controls: controls)
  let ticket = core.previewMission(value, at: 14)
  let shown = try #require(ticket)
  let confirmed = core.confirmByPersonPress(shown, current: value, using: controls, at: 15)
  #expect(confirmed?.scan.first?.confirmedAt == 15)
  var g = start()
  let started = g.observe(.adjacent("shed"), now: 1, online: true)
  let request = try #require(started)
  let body = MissionBody(scanID: UUID(), request: request, mission: flight,
    pictures: Array(repeating: Data([1,2,3]), count: 6))
  let data = try JSONEncoder().encode(body)
  let json = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
  #expect((json["pictures"] as? [String])?.count == 4)
  #expect((json["candidates"] as? [[String: Any]])?.first?["outline"] != nil)
  #expect((json["moment"] as? [String:Any])?["target"] as? String == "shed")
}

@Test func advisoryOrderAndInvalidTiming() throws {
  let a = found("a",x: 1), b = found("b",x: 4)
  let m = Mission(scan: [press(a.area),press(b.area)],mayFly: flight.mayFly,heightLimit: 3)
  var g = MissionGuide(mission: m, halfExtents: h)
  g.update(phase: .flying, areas: [a,b], batteryPercent: 50, now: 0)
  let r = g.observe(.batteryShort, now: 1, online: true)
  let id = try #require(r?.id)
  let data = Data(#"{"action":"reorder","ids":["b","unknown"]}"#.utf8)
  g.receive(data, for: id, now: .nan)
  g.receive(data, for: UUID(), now: 2)
  #expect(g.plan.next == ["a","b"])
  g.receive(data, for: id, now: 2)
  #expect(g.plan.next == ["b","a"])
  #expect(g.explorationMission?.order == ["b","a"])
  let r2 = g.observe(.stalled("b"), now: 3, online: true)
  let id2 = try #require(r2?.id)
  g.receive(Data(#"{"action":"skip","ids":["b"]}"#.utf8), for: id2, now: 4)
  #expect(g.plan.next == ["a"] && g.plan.missing == ["b","a"])
  #expect(g.mission == m)
  let active = try #require(g.explorationMission)
  #expect(active.scan.map(\.id) == ["a"])
  #expect(active.mayFly == m.mayFly && active.avoid == m.avoid && active.heightLimit == m.heightLimit)
}

private func area(_ ring: [SIMD2<Double>]) -> Double {
  ring.indices.map { i in
    let a = ring[i], b = ring[(i + 1) % ring.count]
    return (a.x * b.y - b.x * a.y) / 2
  }.reduce(0, +)
}

@Test func furnitureLampsAndUnseenCeilingDontCutARoom() {
  var map = Grid(), cutter = AreaDiscovery()
  map.step = 0.32
  func add(_ x: Int, _ z: Int, level: Int = 0, _ heights: ClosedRange<Double>, roof: Bool = true) {
    map.cells.append(MissionCell(x: x, z: z, level: level, lower: heights.lowerBound,
      upper: heights.upperBound, roof: roof, coverage: 0, batteryPercent: 1))
  }
  for x in 0..<12 {
    for z in 0..<10 {
      switch (x, z) {
      case (0...2, 0...2): add(x, z, 1.2...2.2, roof: false)  // over a table, ceiling not seen
      case (3, 0...2): add(x, z, 0.3...0.4)  // under it
      case (9...11, 8...9): add(x, z, level: 1, 1.9...2.3)  // over a shelf
      default: add(x, z, 0.3...2.2, roof: (x * 7 + z) % 5 != 0)
      }
    }
  }
  // And a scrap behind a cupboard.
  for x in 14..<17 { add(x, 0, 0.3...2.2) }
  let areas = cutter.discover(map)
  #expect(areas.count == 1 && areas.first?.kind == .room)
  #expect(areas.first.map { abs(abs(area($0.area.outline)) - 120 * 0.32 * 0.32) < 1e-9 } == true)
}

@Test func courtyardKeepsUnknownIslandClosed() {
  var map = Grid(), cutter = AreaDiscovery()
  for x in 0..<7 {
    for z in 0..<7 where x != 3 || z != 3 { map.add(x,z,roof: false) }
  }
  let ground = cutter.discover(map)
  #expect(ground.count > 1)
  #expect(ground.map(\.batteryPercent).reduce(0,+) == 48)
  #expect(ground.count == 2)
  var floor = 0.0
  for region in ground {
    let ring = region.area.outline
    var inside = false
    for i in ring.indices {
      let a = ring[i], b = ring[(i + 1) % ring.count]
      floor += abs(area(ring)) / Double(ring.count)
      if (a.y > 3.5) != (b.y > 3.5), 3.5 < (b.x - a.x) * (3.5 - a.y) / (b.y - a.y) + a.x { inside.toggle() }
    }
    #expect(!inside)
  }
  // Exactly the cells: nothing wider, nothing lost, nothing twice.
  #expect(abs(floor - 48) < 1e-9)
}

/// The way there is 10 of the 12 percent. Rooms the drone flies on into share it.
@Test func areasThatTouchShareOneWayThere() throws {
  func room(_ id: String, _ x: Double, travel: Double = 10) -> FoundArea {
    FoundArea(area: found(id, x: x).area, kind: .room, coverage: 0, batteryPercent: 2 + travel,
      travelPercent: travel)
  }
  let row = [room("a", 0), room("c", 4, travel: 14), room("b", 2)]
  #expect(row.flightPercent == 2 * 3 + 14)
  #expect([room("a", 0), room("far", 30)].flightPercent == 24)
  #expect([FoundArea]().flightPercent == 0)

  let m = Mission(scan: row.map { press($0.area) }, mayFly: [press(proposal())], heightLimit: 4)
  var events = MissionEvents()
  #expect(events.changes(row, mission: m, now: 1, batteryPercent: 20).isEmpty)
  #expect(events.changes(row, mission: m, now: 2, batteryPercent: 19) == [.batteryShort])
}

@Test func thePlanCountsASharedWayOnce() {
  func room(_ id: String, _ x: Double) -> FoundArea {
    FoundArea(area: found(id, x: x).area, kind: .room, coverage: 0, batteryPercent: 45,
      travelPercent: 30)
  }
  let near = [room("a", 0), room("b", 2), room("c", 4)]
  let apart = [room("a", 0), room("b", 20), room("c", 40)]
  for (areas, next) in [(near, ["a", "b", "c"]), (apart, ["a", "b"])] {
    let m = Mission(scan: areas.map { press($0.area) }, mayFly: [press(proposal())], heightLimit: 4)
    var g = MissionGuide(mission: m, halfExtents: h)
    g.update(phase: .flying, areas: areas, batteryPercent: 90, now: 0)
    #expect(g.plan.next == next)
  }
}
