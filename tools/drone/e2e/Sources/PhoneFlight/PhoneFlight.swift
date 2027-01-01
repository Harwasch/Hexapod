import DroneKit
import DroneSimulated
import Foundation

@testable import DroneExplore
@testable import DroneSupport

/// PhoneFlight loss <site> <folder> <python> <codec.py>, called like the harness and with the same
/// SORTIE_ variables: one battery of the app's own loop, from the slide to the ground. `harness`
/// instead of `loss` flies the harness's loop with the same guard, explorer and home.
@main struct PhoneFlight {
  private final class End: @unchecked Sendable { var done = false }

  static func main() {
    setenv("SORTIE_DIRECTION", "1", 1)
    let args = CommandLine.arguments
    guard args.count == 6, ["loss", "harness"].contains(args[1]) else {
      quit("loss|harness <site> <folder> <python> <codec.py>")
    }
    let time = VirtualTime.shared
    time.take()
    let end = End()
    Task.detached {
      do {
        let env = ProcessInfo.processInfo.environment
        let site = try await Site(
          args[2], seed: env["SORTIE_SEED"].flatMap(UInt64.init) ?? 2,
          layout: env["SORTIE_LAYOUT"].flatMap(Int.init) ?? 1).advising(args[3])
        if args[1] == "harness" {
          try await LossFlight(site, directory: args[3], python: args[4], script: args[5]).run()
        } else {
          let flight = try await Rig(
            site, directory: args[3], python: args[4], script: args[5], time)
          try await flight.run()
        }
      } catch { quit("\(error)") }
      end.done = true
    }
    time.run { end.done }
  }
}

final class Rig: @unchecked Sendable {
  /// As the app gets it from the scan and the walls the person saw.
  private final class Ground: Sendable {
    let scan: SpinScan
    let space: ScanSpace
    let plan: FlightPlan
    init(_ site: Site) throws {
      scan = try site.launchScan()
      let world = site.world.space
      // Closed at the doorway, like the app's own room.
      space = ScanSpace(
        outline: site.startingRoom.outline, floor: world.floor, ceiling: world.ceiling,
        throughDoorways: false)
      let area = AreaProposal(
        id: "room", name: "Room", source: .spin, outline: space.outline, error: 0.05)
      plan = FlightPlan(FlightSite(held: [area], mayFly: [area], ceiling: world.ceiling))
    }
  }
  private struct Outcome: Encodable {
    let readings = AircraftReadings.Mode.selected.rawValue
    let requestedSeconds: Int
    let tracker = "DroneTracker"
    let delivery = "phone"
    let loop = "phone"
    let stillAir = PhoneAircraft.stillAir
    let seed: UInt64
    let launch: Double?
    let time: Double
    let landed, contact: Bool
    let remaining: Double?
    let coarse, close, landingError: Double
    let surface: Double?
    let last: String
    let truncated: Bool
    /// Pictures the decoder got without the one they build on.
    let brokenPictures: Int
    /// The app's own word at the end.
    let stage: String
  }
  /// Nobody waits longer than this for the slide.
  private static let patience = 30.0
  /// Pictures a phone gets, one every 30 ms. Assumed: the aircraft moves in steps of 10 ms.
  private static let picture = 3

  private let site: Site
  private let directory: String
  private let time: VirtualTime
  private let seconds: Int
  private let ground: Ground
  private let aircraft: PhoneAircraft
  private let camera: PhoneCamera
  private let mission: DroneMission
  private let guardian: FlightGuard
  private let screen: PhoneScreen
  private let person: PhonePerson
  private let log: FlightLog
  private var over = false

  init(
    _ site: Site, directory: String, python: String, script: String, _ time: VirtualTime
  ) async throws {
    let env = ProcessInfo.processInfo.environment
    guard let seconds = Int(env["SORTIE_SECONDS"] ?? "750"), (1...750).contains(seconds) else {
      throw DroneFailure.refused("Observation length")
    }
    (self.site, self.directory, self.time, self.seconds) = (site, directory, time, seconds)
    let ground = try Ground(site)
    let aircraft = await PhoneAircraft(site.world, time)
    let camera = try PhoneCamera(site, time, python: python, script: script)
    let explorer = DroneExplorer()
    let log = try FlightLog(site, directory, camera, aircraft, explorer, time)
    // As the app's camera screen leaves it after the spin.
    var flow = DroneFlow()
    flow.start()
    flow.mapped()
    let made = Made()
    mission = DroneMission(
      aircraft: aircraft, tracking: PhoneTracker(camera, aircraft.profile, time),
      explorer: explorer, decoder: camera, flow: flow, ceiling: ground.space.ceiling,
      map: { await explorer.missionMap() }, clock: { time.now },
      pause: { try await time.pause($0) },
      guardFactory: { drone, controls in
        let inner = FlightGuard.app(drone: drone, controls: controls, clock: { time.now })
        made.guardian = inner
        return WatchedGuard(inner, log)
      })
    guard let guardian = made.guardian else { throw DroneFailure.unsupported }
    screen = PhoneScreen(mission, time)
    person = try PhonePerson(
      env["SORTIE_LAND_PERSON"] ?? "yes:4", mission, screen, aircraft, time)
    log.person = person
    (self.ground, self.aircraft, self.camera) = (ground, aircraft, camera)
    (self.guardian, self.log) = (guardian, log)
  }
  private final class Made: @unchecked Sendable { var guardian: FlightGuard? }

  func run() async throws {
    await mission.connect()
    Task { [self] in await world() }
    while screen.stage != .place {
      guard time.now < Self.patience else { throw DroneFailure.timedOut }
      try await time.pause(.milliseconds(50), .person)
    }
    Task { [self] in
      do {
        try await place()
      } catch DroneFailure.refused("No usable spin landmarks") where ground.scan.placementDepth != nil {
        // Leave the app in placement. The ordinary no-launch timeout records
        // the grounded result instead of treating a refused scan as a crash.
        try? "No usable spin landmarks".write(
          toFile: directory + "/scan-refusal.txt", atomically: true, encoding: .utf8)
      } catch { quit("The app refused the room: \(error)") }
    }
    Task { [self] in
      while !over {
        person.look()
        try? await time.pause(.milliseconds(50), .person)
      }
    }
    try await watch()
    over = true
    try camera.finish()
    try write()
  }

  private func place() async throws {
    try await mission.place(scan: ground.scan, space: ground.space, plan: ground.plan)
  }

  /// The air moves, the radio talks.
  private func world() async {
    var step = 0
    while !over {
      try? await time.pause(.milliseconds(10), .world)
      step += 1
      await aircraft.step()
      guard step % Self.picture == 0 else { continue }
      let sent = camera.expose(aircraft.moment, at: step * 10)
      Task { [self] in
        try? await time.pause(.milliseconds(sent.delay), .radio)
        let came = time.now - Double(sent.delay - sent.first) / 1000
        aircraft.show(camera.unit(sent.id, came: came))
      }
    }
  }

  private var truncated = false
  private var airborne = false
  private var down: Double?

  /// The guard's 50 ms, until the app itself calls the flight over.
  private func watch() async throws {
    var n = 0
    while true {
      try await time.pause(.milliseconds(50), .guardian)
      n += 1
      try await log.tick(guardian, n)
      if ended() { break }
    }
    try await log.finish()
  }

  private func ended() -> Bool {
    let flight = aircraft.moment.state.flight
    airborne = airborne || flight != .grounded
    if aircraft.launch == nil { return time.now >= Self.patience }
    if airborne && flight == .grounded {
      let since = down ?? time.now
      down = since
      return screen.stage.step == 5 || time.now - since >= 5
    }
    truncated = time.now >= Double(seconds)
    return truncated
  }

  private func write() throws {
    let state = aircraft.moment.state
    let covered = log.coverage
    let outcome = Outcome(
      requestedSeconds: seconds, seed: site.world.seed, launch: aircraft.launch, time: log.end,
      landed: airborne && state.flight == .grounded, contact: state.contact,
      remaining: state.telemetry.batteryPercent, coarse: covered.coarse, close: covered.close,
      landingError: length(state.truth.body.position - site.world.launch.position),
      surface: site.world.home < 8 ? covered.surface : nil, last: log.last, truncated: truncated,
      brokenPictures: camera.broken,
      stage: screen.stage.rawValue)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    let folder = URL(fileURLWithPath: directory)
    try encoder.encode(person.events).write(to: folder.appendingPathComponent("landing.json"))
    try encoder.encode(outcome).write(to: folder.appendingPathComponent("outcome.json"))
  }
  private func length(_ v: SIMD3<Double>) -> Double { (v * v).sum().squareRoot() }
}
