import DroneKit
import DroneMission
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

private let profile = SimulatedWorld.profile

/// Still air. Every real drone's profile allows for gusts of at least 0.45 m/s, and with those the
/// planner has no stop that fits in a doorway of 1.46 m.
private let indoors = DroneProfile(
  model: profile.model, simulated: true, halfExtents: profile.halfExtents, lens: profile.lens,
  gimbalRange: profile.gimbalRange, fullStick: profile.fullStick,
  flightSeconds: profile.flightSeconds, speedCap: profile.speedCap, wind: 0)

/// Everything a drone sees from a ring of spots in one room.
private func looked(_ home: Int, each: (SimulatedWorld, Survey) throws -> Void = { _, _ in }) throws -> Survey {
  let w = SimulatedWorld(home: home)
  let spin = w.spinScan(rgb: false, extended: true)
  var s = Survey(volume: Volume(space: w.space, launch: spin.launch.position))
  for frame in spin.keyframes { s.observe(frame.depth, spin: true) }
  try s.volume.mesh(spin)
  try each(w, s)
  var time = 1.0
  for x in [-1.0, 0, 1] {
    for z in [-0.8, 0, 0.8] {
      for turn in 0..<8 {
        let pose = SimulatedWorld.pose(at: Point(x, 1.3, z), yaw: Double(turn) * .pi / 4)
        s.observe(w.depth(camera: pose, width: 192, height: 108, time: time))
        time += 1
      }
    }
    try each(w, s)
  }
  return s
}

/// Homes 0 to 6 once fell into 9, 10, 10, 11, 15, 43 and 18 areas around the furniture, and the yard
/// into 144 around its trees.
@Test(arguments: 0..<8) func aHomeIsAFewAreas(home: Int) throws {
  let survey = try looked(home)
  var cutter = AreaDiscovery()
  let map = survey.topView(profile: profile)
  let areas = cutter.discover(map)
  if home == 7 {
    // The fence is 1.8 m tall. Rays reach the trees eight metres
    // beyond it, but there is no second storey above this yard.
    #expect(areas.allSatisfy { $0.kind != .level })
    let bounds = survey.volume.space.outline[2]
    for area in areas {
      for point in area.area.outline {
        #expect(abs(point.x) <= bounds.x + map.step && abs(point.y) <= bounds.y + map.step)
      }
    }
  }
  #expect((1...(home == 7 ? 3 : 1)).contains(areas.count))
  #expect(Set(areas.map(\.id)).count == areas.count)
}

/// A line of sight to a distant tree across a fence is air, not a floor
/// in the sky. A measured terrace at that same height is a real area.
@Test func anOpenViewNeedsGroundBelowIt() {
  let space = ScanSpace(
    outline: [[-4, -4], [4, -4], [4, 4], [-4, 4]], floor: 0, ceiling: 4,
    throughDoorways: false)
  var survey = Survey(volume: Volume(space: space, launch: [0, 0.06, 0]))
  for x in Int32(-10)...10 {
    for z in Int32(-10)...10 {
      // Seeing the pad far below does not establish another storey.
      survey.volume.floorReturns.insert(Key(x, 0, z))
      for y in Int32(15)...23 { survey.volume.mark(Key(x, y, z), solid: false) }
    }
  }
  #expect(survey.topView(profile: profile).cells.isEmpty)
  #expect(survey.volume.state(Key(0, 18, 0)) == .free)
  for x in Int32(-10)...10 {
    for z in Int32(-10)...10 { survey.volume.mark(Key(x, 14, z), solid: true) }
  }
  // Solid hits alone (e.g. the side of the fence) do not establish ground.
  #expect(survey.topView(profile: profile).cells.isEmpty)
  for x in Int32(-10)...10 {
    for z in Int32(-10)...10 {
      survey.volume.support[Key(x, 0, z), default: Support(seen: 1)].add(2.35, sigma: 0)
    }
  }
  let cells = survey.topView(profile: profile).cells
  #expect(!cells.isEmpty)
  #expect(cells.allSatisfy { $0.level == 1 })
}

/// All the questions while the map grows, for a person who confirmed one room, or half of the only
/// one, and says no to everything.
@Test(arguments: 0..<8) func aFlightAsksAFewQuestions(home: Int) throws {
  var cutter = AreaDiscovery()
  var events = MissionEvents()
  var mission: Mission?
  var asked = Set<String>()
  var time = 0.0
  var beyond = 0.0
  var shut = false
  _ = try looked(home) { world, survey in
    if mission == nil {
      let b = world.space.outline[2]
      let near = world.doorway?.z ?? 0
      let room = AreaProposal(
        id: "room", name: "Room", source: .spin,
        outline: [.init(-b.x, near), .init(b.x, near), b, .init(-b.x, b.y)], error: 0.05)
      let area = try #require(room.confirmedByPersonPress(shown: room, at: 0))
      mission = Mission(scan: [area], mayFly: [area], heightLimit: world.space.ceiling)
    }
    time += 100
    let map = survey.topView(
      profile: indoors, home: survey.volume.launch + Point(0, 1.2, 0))
    // Read from the map and the world themselves, not from what is being tested.
    let line = world.doorway?.z ?? 0
    beyond =
      Double(map.cells.filter { (Double($0.z) + 1) * map.step <= line }.count) * map.step * map.step
    if let door = world.doorway {
      let middle = door - Point(0, 0, 0.06)
      shut = world.boxes.contains { box in
        (0..<3).allSatisfy { box.low[$0] <= middle[$0] && middle[$0] <= box.high[$0] }
      }
    }
    let areas = cutter.discover(
      map, mission: mission, halfExtents: profile.halfExtents, clearance: indoors.clearance)
    for event in events.changes(areas, mission: mission!, now: time, batteryPercent: 90) {
      guard case .adjacent(let id) = event, let area = areas.first(where: { $0.id == id }),
        mission!.canPropose(
          area.area, halfExtents: profile.halfExtents, clearance: indoors.clearance)
      else { continue }
      asked.insert(id)
    }
  }
  #expect(asked.count <= 2)
  // A panel fills the doorway of home 3, so there is no second room to see. Everywhere else the
  // ground beyond is asked about or known to be out of reach, never lost.
  #expect(shut == (home == 3))
  if shut {
    #expect(beyond == 0 && asked.isEmpty && cutter.closed.isEmpty)
  } else {
    #expect(beyond >= 1 && asked.count + cutter.closed.count >= 1)
  }
}

/// Seconds from take-off to touchdown, the middle of each home's finished flights in the simulator.
@Test(arguments: [(0, 345.0), (3, 277), (4, 410)])
func aRoomCostsAboutWhatItsFlightTakes(home: Int, seconds: Double) throws {
  func total(_ survey: Survey) -> Double {
    var cutter = AreaDiscovery()
    return cutter.discover(survey.topView(profile: profile)).flightPercent
  }
  var survey = try looked(home)
  let left = total(survey)
  // The whole floor known and nothing scanned yet, which is what those flights had to do.
  survey.sightings = [:]
  let whole = total(survey)
  let flown = 100 * seconds / profile.flightSeconds
  #expect(abs(whole - flown) < 0.15 * flown, "\(whole) \(flown)")
  #expect(left < whole)
}

/// A map of the factory seen from above. `half` is the part in metres around `middle`.
private func hall(_ middle: Flat, _ half: Flat, detail: Mission.Detail) throws -> FoundArea {
  let w = SimulatedWorld(site: .factory)
  var volume = Volume(space: w.space, launch: w.launch.position)
  let site = AreaProposal(
    id: "site", name: "Site", source: .plan, outline: w.space.outline, error: 0.1)
  let area = try #require(site.confirmedByPersonPress(shown: site, at: 0))
  volume.mission = Mission(scan: [area], mayFly: [area], detail: detail, heightLimit: 5)
  var grid = SurveyGrid(w.space)
  let low = middle - half
  let high = middle + half
  for x in SurveyGrid.bin(low.x)...SurveyGrid.bin(high.x) {
    for z in SurveyGrid.bin(low.y)...SurveyGrid.bin(high.y) {
      grid.columns[SurveyGrid.id(x, z)] = SurveyGrid.Column(open: 0x1ff)
    }
  }
  var cutter = AreaDiscovery()
  let found = cutter.discover(grid.topView(volume: volume, profile: profile, detail: Detail()))
  return try #require(found.first)
}

@Test func aFactoryBayFitsInABatteryAndTheWholeHallDoesNot() throws {
  let near = try hall([15, 0], [10, 7.5], detail: .overview)
  let far = try hall([40, 0], [10, 7.5], detail: .overview)
  let close = try hall([15, 0], [10, 7.5], detail: .standard)
  let whole = try hall([0, 0], [55, 33], detail: .overview)
  // 300 m² at the 3.5 m² a second the simulated flights managed, and the way there and back.
  #expect(near.batteryPercent > 10 && near.batteryPercent < 20)
  // Farther away it is the way that costs more: 25 m twice, once for the area.
  #expect(abs(far.batteryPercent - near.batteryPercent - 100 * 2 * 25 / 0.5 / 720) < 0.5)
  #expect(close.batteryPercent > 1.5 * near.batteryPercent && close.batteryPercent < 60)
  // It took more than three batteries there.
  #expect(whole.batteryPercent == 100)
}

/// The real guard, explorer, map and guide in a home with a second room behind an open doorway.
/// Only the front room is confirmed before take-off.
private final class Visit {
  let world: SimulatedWorld
  let front: ScanSpace
  let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  var core: FlightGuardCore
  var guide: MissionGuide
  var survey = OpeningSurvey()
  let says: MissionAnswer.Choice
  var asked: MissionQuestion?
  var launchDecision: FlightGuardCore.Decision?
  var farthest = Double.infinity
  var strayed = 0
  var gap = Double.infinity

  init(_ home: Int, says: MissionAnswer.Choice) throws {
    self.says = says
    world = SimulatedWorld(home: home, seed: 2)
    let door = try #require(world.doorway)
    let b = world.space.outline[2]
    front = ScanSpace(
      outline: [.init(-b.x, door.z), .init(b.x, door.z), b, .init(-b.x, b.y)], floor: 0,
      ceiling: world.space.ceiling, throughDoorways: false)
    core = FlightGuardCore(profile: indoors, controls: controls)
    let room = AreaProposal(
      id: "room", name: "Room", source: .spin, outline: front.outline, error: 0.05)
    let draft = Mission(
      scan: [Area(room)], mayFly: [Area(room)], launches: [world.launch.position],
      heightLimit: world.space.ceiling)
    let ticket = core.previewMission(draft, at: 0)
    let shown = try #require(ticket)
    let confirmed = core.confirmByPersonPress(shown, current: draft, using: controls, at: 0.1)
    guide = MissionGuide(
      mission: try #require(confirmed), halfExtents: profile.halfExtents,
      clearance: indoors.clearance, surveyOpenings: true)
  }

  var through: Bool { farthest < world.doorway!.z - 1.2 }
  var outcome: Outcome {
    Outcome(
      door: world.doorway!.z, farthest: farthest, gap: gap, strayed: strayed,
      outlines: guide.mission.mayFly.count, question: asked, launch: launchDecision)
  }

  func begin(_ explorer: isolated DroneExplorer) throws {
    let spin = world.spinScan(rgb: false, extended: true)
    survey = OpeningSurvey(spin: spin, registrationBound: 0.02)
    try explorer.begin(scan: spin, space: front, profile: indoors, resume: nil)
  }

  func step(_ tick: Int, _ state: SimulationState, _ explorer: isolated DroneExplorer)
    -> FlightGuardCore.Decision
  {
    let pose = state.estimate()
    if tick % 5 == 0, state.flight == .flying || state.flight == .landing,
      pose.time >= state.now - 0.3, let video = state.video, let camera = pose.camera
    {
      var d = video.world.depth(camera: video.camera, width: 48, height: 27, time: video.time)
      d.camera = camera
      d.relativeError = 0.025
      d.positionBound = pose.positionBound(age: 0)
      explorer.observe(d)
    }
    let body = state.truth.body.position
    if state.flight == .flying {
      farthest = min(farthest, body.z)
      gap = min(gap, world.clearance(at: body, halfExtents: profile.halfExtents))
      if !guide.mission.allows(body, halfExtents: profile.halfExtents) { strayed += 1 }
    }
    let decision = core.step(
      now: state.now, wish: explorer.wish(pose: pose, telemetry: state.telemetry, now: state.now),
      pose: pose, telemetry: state.telemetry, pictureAt: state.video?.time ?? -.infinity,
      space: explorer.freeSpace(), appAt: state.now, command: tick == 8 ? .takeOff : .none,
      returnBudget: explorer.currentReturnBudget)
    explorer.observeGuard(decision.reason, at: state.now, windAllowance: core.windAllowance)
    return decision
  }

  /// What the app sends once the first room is finished: the same permission, the new area to scan.
  func only(_ mission: Mission) -> Mission {
    Mission(
      scan: [mission.scan.last!], mayFly: mission.mayFly, avoid: mission.avoid,
      launches: mission.launches, detail: mission.detail, heightLimit: mission.heightLimit)
  }

  /// Survey the paired exposure before the navigation map erodes the gap.
  func ask(_ state: SimulationState) -> Mission? {
    let pose = state.estimate()
    guard state.flight == .flying, pose.usableLock, let camera = pose.camera,
      let video = state.video, video.time == pose.time else { return nil }
    let view = video.picture(width: 320, height: 180, rgb: false)
    var depth = view.depth
    depth.camera = camera
    depth.positionBound = pose.positionBound(age: 0)
    let seen = survey.observe(depth, picture: view.picture, mission: guide.mission, floor: front.floor,
      kind: .door, profile: SimulatedWorld.profile, now: state.now)
    guide.update(phase: .flying, areas: [], batteryPercent: 70, now: state.now)
    guide.observeOpenings(seen, now: state.now)
    guard asked == nil, let q = guide.question, let opening = guide.opening else { return nil }
    asked = q
    let draft = guide.mission.proposingAddition(q.target.area)
    let ticket = core.previewMission(draft, at: state.now)
    let answer = MissionAnswer(questionID: q.id, choice: says)
    let taken = guide.answerOpening(
      answer, shown: q.target.area, pictureMs: opening.pictureMs, now: state.now)
    #expect(taken)
    guard taken, says == .scan else { return nil }
    guard guide.mission.canPropose(
        q.target.area, halfExtents: profile.halfExtents, clearance: indoors.clearance),
      let ticket,
      let mission = core.confirmByPersonPress(ticket, current: draft, using: controls, at: state.now),
      guide.installOpening(q.id, confirmed: mission, now: state.now)
    else {
      core.withdrawArea(q.target.id)
      guide.cannotFit(q.id)
      return nil
    }
    return mission
  }
}

private struct Outcome: Sendable {
  let door, farthest, gap: Double
  let strayed, outlines: Int
  let question: MissionQuestion?
  let launch: FlightGuardCore.Decision?

  /// The current guard also checks the exposed launch shaft. If it vetoes
  /// takeoff there can be no in-flight observation or crossing. Require that
  /// specific veto, never count silence or a failed launch as a room scan.
  var draughtVeto: Bool {
    guard launch?.reason == .noDraughtStop else { return false }
    #expect(launch?.action == FlightGuardCore.Action.none)
    #expect(farthest == .infinity && strayed == 0)
    #expect(outlines == 1 && question == nil)
    return true
  }
}

/// By reference: a pose may not live in an async function while that waits.
private final class Moment: Sendable {
  let state: SimulationState
  init(_ state: SimulationState) { self.state = state }
}
private func advance(_ drone: SimulatedDrone, by seconds: Double = 0.05) async -> Moment {
  Moment(await drone.advance(by: seconds))
}

private func fly(
  _ home: Int, says: MissionAnswer.Choice, seconds: Double, explorer: isolated DroneExplorer
) async throws -> Outcome {
  let visit = try Visit(home, says: says)
  let drone = SimulatedDrone(world: visit.world)
  try await explorer.configure(mission: visit.guide.mission, aircraftCeiling: 15, legalCeiling: 12)
  try visit.begin(explorer)
  _ = await drone.connect()
  var moment = await advance(drone, by: 0.25)
  for tick in 0..<Int(seconds * 20) {
    let decision = visit.step(tick, moment.state, explorer)
    if tick == 8 {
      visit.launchDecision = decision
      print("Home", home, "launch", decision.reason, decision.action)
    }
    switch decision.action {
    case .takeOff: try await drone.takeOff()
    case .land:
      try await drone.land()
      visit.core.landAccepted(at: moment.state.now)
    default: break
    }
    if let pitch = decision.gimbalPitch { try await drone.setGimbal(pitch: pitch) }
    await drone.setSticks(decision.sticks)
    if tick % 20 == 0, let mission = visit.ask(moment.state) {
      try await explorer.configure(
        mission: visit.only(mission), aircraftCeiling: 15, legalCeiling: 12)
    }
    moment = await advance(drone)
    if (tick > 200 && moment.state.flight == .grounded) || visit.through { break }
  }
  return visit.outcome
}

/// Replay rendered observations inside the confirmed front room. This
/// tests what is visible independently of whether the guard can launch here.
private func doorwayReplay(_ home: Int, _ choice: MissionAnswer.Choice) throws {
  let visit = try Visit(home, says: choice)
  let world = visit.world
  let original = visit.guide.mission
  func frame(_ x: Double, _ t: Double) -> SpinScan.Keyframe {
    let pose = SimulatedWorld.pose(at: [x, 1, visit.front.outline[0].y + 2.4], yaw: 0)
    return world.render(camera: pose, width: 320, height: 180, time: t, rgb: false)
  }
  let spin = SpinScan(vertices: [], triangles: [], keyframes: [frame(0, 0)], launch: world.launch)
  var survey = OpeningSurvey(spin: spin, registrationBound: 0.02)
  var guide = MissionGuide(mission: original, halfExtents: profile.halfExtents, surveyOpenings: true)
  for view in [frame(-0.22, 1), frame(0.22, 2)] {
    let now = view.picture.time
    guide.update(phase: .flying, areas: [], batteryPercent: 70, now: now)
    let seen = survey.observe(view.depth, picture: view.picture, mission: guide.mission, floor: 0,
      kind: .door, profile: SimulatedWorld.profile, now: now)
    guide.observeOpenings(seen, now: now)
    if now == 1 { #expect(guide.question == nil) }
  }
  let q = try #require(guide.question)
  #expect(q.target.batteryPercent > 3 && q.target.batteryPercent < 60)
  #expect(guide.opening?.picture == frame(0.22, 2).picture)
  let answer = MissionAnswer(questionID: q.id, choice: choice)
  let taken = guide.answerOpening(answer, shown: q.target.area, pictureMs: 2000, now: 3)
  #expect(taken)
  #expect(guide.mission == original)
  if choice == .scan {
    #expect(guide.requests.map(\.state) == [.waiting])
    let refused = guide.cannotFit(q.id)
    #expect(refused)
  }
  guide.update(phase: .landed, areas: [], batteryPercent: 0, now: 90)
  #expect(guide.leftOver.map(\.target.area) == (choice == .scan ? [q.target.area] : []))
  #expect(guide.mission == original && guide.question == nil)
}

@Test(arguments: [1, 5]) func aYesLetsTheDroneThroughTheDoorway(home: Int) async throws {
  let flight = try await fly(home, says: .scan, seconds: 400, explorer: DroneExplorer())
  try doorwayReplay(home, .scan)
  if flight.draughtVeto { return }
  let q = try #require(flight.question)
  #expect(q.target.batteryPercent > 3 && q.target.batteryPercent < 60)
  #expect(flight.outlines == 2)
  #expect(flight.farthest < flight.door - 0.8, "\(flight)")
  #expect(flight.strayed == 0 && flight.gap > 0.1, "\(flight)")
}

@Test(arguments: [1, 5]) func aNoKeepsItInTheRoom(home: Int) async throws {
  let flight = try await fly(home, says: .notNow, seconds: 100, explorer: DroneExplorer())
  try doorwayReplay(home, .notNow)
  if flight.draughtVeto { return }
  #expect(flight.question != nil && flight.outlines == 1)
  #expect(flight.farthest > flight.door)
  #expect(flight.strayed == 0)
}
