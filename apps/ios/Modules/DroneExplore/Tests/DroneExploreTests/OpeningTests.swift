import DroneKit
import DroneMission
import DroneSimulated
import Foundation
import Testing

@testable import DroneExplore

/// With the wind every real drone has to allow for.
private let profile = SimulatedWorld.profile

/// Two rooms of 6 by 4 m, seen completely, and an opening of a given width in the wall at z = -2.
/// The drone starts in the front one, the only one confirmed.
private struct Rooms {
  let front = ScanSpace(
    outline: [[-3, -2], [3, -2], [3, 2], [-3, 2]], floor: 0, ceiling: 2.72, throughDoorways: false)
  let launch = Point(0, 0.06, 0)
  var home: Point { launch + Point(0, 1.2, 0) }
  var volume: Volume

  init(opening: Double) {
    volume = Volume(space: front, launch: launch)
    let low = Key(Point(-3.2, 0.01, -6.4))
    let high = Key(Point(3.2, 2.9, 2.2))
    for x in low.x...high.x {
      for z in low.z...high.z {
        for y in low.y...high.y {
          let p = Key(x, y, z).centre
          let half = Key.size / 2
          // Air is a cube with no wall anywhere in it.
          let inside = abs(p.x) + half < 3 && p.y - half > 0 && p.y + half < 2.72
          let rooms = (p.z - half > -2 && p.z + half < 2) || (p.z - half > -6 && p.z + half < -2.12)
          let through = abs(p.x) + half < opening / 2 && p.z + half < 2 && p.z - half > -6
          volume.mark(Key(x, y, z), solid: !(inside && (rooms || through)))
        }
      }
    }
  }
}

/// The guard with the map it would have, and a drone that does exactly as it is told.
private struct Flight {
  var rooms: Rooms
  let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  var core: FlightGuardCore
  var at = Point(0, 0.06, 0)
  var time = 0.0
  var moving = Point.zero

  init(_ rooms: Rooms) throws {
    self.rooms = rooms
    core = FlightGuardCore(profile: profile, controls: controls)
    let area = Area(
      AreaProposal(
        id: "room", name: "Room", source: .spin, outline: rooms.front.outline, error: 0.05))
    let confirmed = press(
      Mission(
        scan: [area], mayFly: [area], launches: [rooms.launch], heightLimit: rooms.front.ceiling))
    let mission = try #require(confirmed)
    // The simulator's own flights prove the lift. This one starts at height.
    self.rooms.volume.mission = mission
    self.rooms.volume.ground = false
    at = rooms.home
  }

  mutating func press(_ draft: Mission) -> Mission? {
    time += 0.01
    guard let shown = core.previewMission(draft, at: time) else { return nil }
    time += 0.01
    return core.confirmByPersonPress(shown, current: draft, using: controls, at: time)
  }

  func question() throws -> (asked: MissionQuestion?, closed: [FoundArea]) {
    var survey = Survey(volume: rooms.volume)
    survey.volume.mission = core.mission
    let mission = try #require(core.mission)
    var cutter = AreaDiscovery()
    var events = MissionEvents()
    var guide = MissionGuide(
      mission: mission, halfExtents: profile.halfExtents, clearance: profile.clearance)
    let areas = cutter.discover(
      survey.topView(profile: profile, home: rooms.home), mission: mission,
      halfExtents: profile.halfExtents, clearance: profile.clearance)
    guide.update(phase: .flying, areas: areas, batteryPercent: 90, now: 1)
    for event in events.changes(areas, mission: mission, now: 1, batteryPercent: 90) {
      guide.observe(event, now: 1, online: false)
    }
    return (guide.question, cutter.closed)
  }

  /// The planner's way to a stop in the middle of the other room, with its own box.
  func way() -> [Point] {
    let radius = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let box = Point(radius, profile.halfExtents.y, radius) + profile.clearance
    let routes = Routes(map: rooms.volume, box: box, from: rooms.home, home: rooms.home)
    return routes.path(to: rooms.home + Point(0, 0, -13 * Routes.spacing))
  }

  /// The guard takes an addition only from a drone in the air. That is flown in AreaTests.
  mutating func allow(_ area: AreaProposal) throws {
    let before = try #require(core.mission)
    let added = try #require(area.confirmedByPersonPress(shown: area, at: time))
    let mission = Mission(
      scan: before.scan + [added], mayFly: before.mayFly + [added], launches: before.launches,
      heightLimit: before.heightLimit)
    rooms.volume.mission = mission
    rooms.volume.open(mission)
  }
}

@Test func aDoorwayTooNarrowForTheWindIsNeverAsked() throws {
  // An ordinary door, and the doorway of the simulated homes.
  for width in [0.9, 1.46] {
    let flight = try Flight(Rooms(opening: width))
    let look = try flight.question()
    #expect(look.asked == nil, "\(width)")
    #expect(look.closed.count == 1, "\(width)")
  }
}

/// The app closes every space at its doorways. Only a confirmed area behind one opens it.
@Test func aClosedSpaceOpensOnlyAtTheDoorwayOfAYes() throws {
  var flight = try Flight(Rooms(opening: 1.46))
  let door = Passage(centre: Point(0, 1, -2), forward: Point(0, 0, -1))
  let back = Passage(centre: door.centre, forward: -door.forward)
  let other = Passage(centre: Point(3, 1, 0), forward: Point(1, 0, 0))
  func open(_ passage: Passage, home: Bool = false) -> Bool {
    passage.isOpen(in: flight.rooms.volume, flight.rooms.volume.mission, goingHome: home)
  }
  for home in [false, true] {
    #expect(!open(door, home: home) && !open(back, home: home) && !open(other, home: home))
  }
  try flight.allow(
    AreaProposal(
      id: "opening-1", name: "Room 2", source: .found,
      outline: [[-0.6, -5], [0.6, -5], [0.6, -1.5], [-0.6, -1.5]], error: 0.05, floor: 0.2,
      ceiling: 2))
  #expect(open(door) && open(back, home: true))
  // Out of the added room through any doorway but the way home is not part of that yes.
  #expect(!open(back) && !open(other) && !open(other, home: true))
}

@Test func anOpeningOfTwoMetresIsAskedAndHasAWay() throws {
  var flight = try Flight(Rooms(opening: 2))
  let look = try flight.question()
  let target = try #require(look.asked).target
  #expect(look.closed.isEmpty)
  #expect(flight.way().isEmpty)
  try flight.allow(target.area)
  #expect(flight.way().last.map { $0.z < -4 } == true)
  // A yes that was forced for a door the drone can't pass gives the planner nothing.
  var narrow = try Flight(Rooms(opening: 0.9))
  try narrow.allow(target.area)
  #expect(narrow.way().isEmpty)
}
