import DroneKit
import DroneSimulated
import Foundation

enum PositionNotice { static let warning = "position easier than real" }

extension SpinScan {
  static let walkingBound = 0.06
  /// C seeds landmarks from fixed spin frames. It receives no per-frame
  /// handheld drift estimate. Keep the walking pairs for G, which consumes
  /// their uncertainty when deciding whether a voxel is clear.
  var padSpin: SpinScan {
    var fixed = self
    // A later phone frame can also reach a 6 cm bound at 48 seconds.
    fixed.keyframes.removeAll {
      $0.depth.positionBound == Self.walkingBound && $0.depth.clearRanges != nil
    }
    return fixed
  }
}

struct Site {
  private(set) var world: SimulatedWorld
  // Occupants can obscure room surfaces, never become coverage targets.
  private(set) var unoccupied: SimulatedWorld
  #if SORTIE_GUIDED
    private(set) var fixtureRoute: RouteFixture?
  #endif
  let passage: Passage?
  // The spin frame has no geodetic reference. The simulated compass puts the
  // east-west boundary of the south pasture through the east barn approach.
  var north: SIMD2<Double> { world.home == 9 ? SIMD2(13, -8) / sqrt(233.0) : [0, -1] }
  let lot: AreaProposal
  let avoid: [AreaProposal]

  init(
    _ name: String, pad: SIMD2<Double> = [20, 32.5], fixture: SimulatedWorld? = nil,
    seed: UInt64 = 2, layout: Int = 1
  ) throws {
    passage = Passage(rawValue: name)
    let thin = ProcessInfo.processInfo.environment["SORTIE_THIN"] ?? "dark"
    func room(_ number: Int) throws -> SimulatedWorld {
      #if SORTIE_THIN
        guard let mode = SimulatedWorld.ThinObjects(rawValue: thin) else {
          throw DroneFailure.refused("Unknown thin object treatment")
        }
        return SimulatedWorld(home: number, seed: seed, thin: mode)
      #else
        guard thin == "dark" else { throw DroneFailure.refused("Simulator lacks thin objects") }
        return SimulatedWorld(home: number, seed: seed)
      #endif
    }
    switch name {
    case "straight": world = SimulatedWorld(pastureSeed: seed)
    case "glass": world = try room(4)
    case "homes" where (1...8).contains(seed):
      world = try room(Int(seed % 8))
    case "homes" where (9...40).contains(seed):
      #if SORTIE_PLANS
        world = try HomePlan(seed).world
      #else
        throw DroneFailure.refused("Extended homes require the pinned simulator")
      #endif
    case "home":
      guard (0...7).contains(layout) else { throw DroneFailure.refused("Unknown layout") }
      world = try room(layout)
    case "doorway", "lowlight": world = try room(1)
    case "factory-centre": world = SimulatedWorld(site: .factory, seed: seed)
    case "factory":
      // Clear aisle facing the first machine within the phone's 5 m range.
      world = try SimulatedWorld(site: .factory, seed: seed).launching(at: [2, -5])
    case "ranch":
      // Start beside the east barn, with a facade in LiDAR range.
      world = try SimulatedWorld(site: .property, seed: seed).launching(at: pad)
    default:
      guard let fixture else { throw DroneFailure.refused("Unknown site") }
      world = fixture
    }
    let texture = ProcessInfo.processInfo.environment["SORTIE_WALLS"] ?? "same"
    #if SORTIE_WALLS
      guard let selected = SimulatedWorld.WallTextures(rawValue: texture) else {
        throw DroneFailure.refused("Unknown surface treatment")
      }
      world.walls = selected
    #else
      guard texture == "same" else {
        throw DroneFailure.refused("Simulator lacks independent walls")
      }
    #endif
    unoccupied = world
    if let script = ProcessInfo.processInfo.environment["SORTIE_PEOPLE"] {
      #if SORTIE_PEOPLE
        let fields = script.components(separatedBy: ":")
        guard name == "home", fields.count == 2, let number = UInt64(fields[1]),
          let kind = People.Scenario(rawValue: fields[0])
        else { throw DroneFailure.refused("Invalid people scenario") }
        try world.populate(kind, seed: number)
      #else
        throw DroneFailure.refused("Simulator lacks people")
      #endif
    }
    lot = AreaProposal(
      id: "lot", name: name.capitalized, source: .parcel,
      outline: world.space.outline, error: 0.1)
    avoid = world.boxes.filter { $0.finish == .wire }.map { wire in
      let x = wire.low.x - 2
      let z = wire.low.z - 2
      let u = wire.high.x + 2
      let v = wire.high.z + 2
      return AreaProposal(
        id: "wire", name: "Wire", source: .drawn,
        outline: [[x, z], [u, z], [u, v], [x, v]], error: 0.2)
    }
    let env = ProcessInfo.processInfo.environment
    if let mode = env["SORTIE_TOUR_ROUTE"] {
      #if SORTIE_GUIDED
        guard name == "home", env["SORTIE_DIRECTION"] == "1", env["SORTIE_CEILING"] == nil,
          env["SORTIE_PEOPLE"] == nil, thin == "dark"
        else { throw DroneFailure.refused("Expected a guarded static home") }
        let fixture = try RouteFixture(self, mode: mode)
        fixture.install(in: &world)
        unoccupied = world
        fixtureRoute = fixture
      #else
        throw DroneFailure.refused("Selected build lacks guarded tour support")
      #endif
    }
  }

  /// Both measured lots are rectangles. A segment between any two points
  /// in a convex lot also stays in it. Do not extend this check to parcels
  /// with concavities or exclusions.
  func covers(_ target: [SIMD2<Double>]) -> Bool {
    let lo = lot.outline[0]
    let hi = lot.outline[2]
    return target.count >= 3
      && target.allSatisfy {
        $0.x >= lo.x && $0.y >= lo.y && $0.x <= hi.x && $0.y <= hi.y
      }
  }

  func placed(for scan: SpinScan) throws -> Site {
    let p = scan.launch.position
    if p == world.launch.position { return self }
    var site = self
    site.world = try world.launching(at: [p.x, p.z])
    site.unoccupied = try unoccupied.launching(at: [p.x, p.z])
    guard site.world.launch == scan.launch else { throw DroneFailure.refused("Moved pad") }
    return site
  }

  func spin() -> SpinScan {
    var world = self.world
    if passage == .doorway { world.closeDoor() }
    var scan = world.spinScan(extended: true)
    if world.home == 9 {
      // Overlapping handheld pairs looking back across the pad. Use ScanSim's
      // parallax model only for these phone views. Aircraft depth comes from C.
      var stereo = Stereo()
      let start = world.launch.position + P(0, 1, 0)
      for i in 0..<8 {
        let yaw = Double(i) * Double.pi / 4
        let forward = P(sin(yaw), 0, -cos(yaw))
        let right = P(cos(yaw), 0, sin(yaw))
        for offset in [-1.5, -0.5, 0.5, 1.5] {
          let p = start + P(0, 0.97, 0) - forward * 3.5 + offset * right
          guard
            !world.boxes.dropFirst().contains(where: {
              $0.intersects(from: start, to: p - P(0, 1, 0), halfExtents: P(0.32, 1, 0.32))
            })
          else { continue }
          let view = SimulatedWorld.pose(at: p, yaw: yaw, pitch: -0.32)
          let time = Double(scan.keyframes.count) / 2
          var frame = world.render(camera: view, time: time)
          frame.depth = stereo.sample(
            world, truth: view, estimate: world.phonePose(view, time: time),
            bound: SpinScan.walkingBound,
            time: time, handheld: true)
          scan.keyframes.append(frame)
        }
      }
    }
    return Self.lowerPhone(in: world, after: scan)
  }

  static func lowerPhone(in world: SimulatedWorld, after initial: SpinScan) -> SpinScan {
    var scan = initial
    // Lower the simulated phone to the pad before placing the aircraft.
    // Keep the same LiDAR range limit, even on the open property.
    for i in 0...5 {
      let p = world.launch.position + P(0.008, 1.205 - 0.24 * Double(i), 0.008)
      let view = SimulatedWorld.pose(at: p, yaw: 0)
      let time = Double(scan.keyframes.count) / 2
      var frame = world.render(camera: view, time: time)
      frame.depth = world.phoneDepth(camera: view, time: time)
      scan.keyframes.append(frame)
    }
    return scan
  }
}

func emit(_ value: some Encodable) throws {
  var data = try JSONEncoder().encode(value)
  data.append(10)
  try FileHandle.standardOutput.write(contentsOf: data)
}

// Private pipe from fake_neo2. The phone process never receives these records.
struct Input: Decodable {
  var dt, pitch: Double
  var sticks: Sticks
  var launch, land, image, vehicle, loss: Bool
}

struct Measurement: Encodable {
  var time: Double
  var body, camera: Pose
  var velocity: P
  var packet: AircraftReadings.Packet?
  var telemetry: Telemetry
  var contact: Bool
  var flight: Telemetry.Flight
  var landingError: Double
  var coarse, close, surface: Double
}

func simulate(_ stage: Stage) async throws {
  let air = stage.aircraft()
  _ = await air.connect()
  try await serve(stage, air: air)
}

extension Stage {
  @inline(never)
  fileprivate func aircraft() -> SimulatedDrone { SimulatedDrone(world: site.world) }
}

// A synchronous step inside the isolated simulator avoids splitting state
// and packet across actor hops and keeps the async frame small on Linux.
private func serve(_ stage: Stage, air: isolated SimulatedDrone) throws {
  let world = stage.site.world
  var plan = Footprint(world)
  var walls = world.home < 8 ? Surface(world) : nil
  let origin = world.launch.position
  var lastSeen = -1.0
  var sensor = Sensor()
  while let line = readLine() {
    let command = try JSONDecoder().decode(Input.self, from: Data(line.utf8))
    if command.launch { try air.takeOff() }
    if command.vehicle { air.inject(.vehicle) }
    if command.land { try air.land() }
    if command.loss { air.inject(.lostLink) }
    if air.state().connected {
      try air.setGimbal(pitch: command.pitch)
      // The fixture peer is calibrated at 1 m/s, the physics backend at 3.
      var s = command.sticks
      s.right /= 3
      s.forward /= 3
      air.setSticks(s)
    }
    let state = air.advance(by: command.dt)
    let e = state.truth
    let p = e.body.position
    if command.image, state.flight == .flying, e.time - lastSeen >= 0.25 {
      plan.observe(e)
      walls?.observe(e)
      lastSeen = e.time
    }
    try emit(
      Measurement(
        time: e.time, body: e.body, camera: e.camera, velocity: e.velocity,
        packet: air.controllerPacket, telemetry: state.telemetry, contact: state.contact,
        flight: state.flight,
        landingError: hypot(p.x - origin.x, p.z - origin.z), coarse: plan.coarse, close: plan.close,
        surface: walls?.coverage ?? 0))
    if command.image {
      let picture = e.picture().picture
      try FileHandle.standardOutput.write(
        contentsOf: Data(sensor.expose(picture.rgb!, channels: 3)))
    }
  }
}

struct SpinImage: Encodable {
  let origin: SIMD2<Double>
  let camera: Pose
  let width, height: Int
  let depth: [Float]
  let rgb: Data
}

func exportSpin(_ site: Site) throws {
  for key in site.spin().keyframes {
    try emit(
      SpinImage(
        origin: SIMD2(site.world.launch.position.x, site.world.launch.position.z),
        camera: key.depth.camera, width: key.depth.width,
        height: key.depth.height, depth: key.depth.metres, rgb: Data(key.picture.rgb!)))
  }
}

// Deferred high-resolution sensor readout. This branch runs after landing.
// Only the renderer uses the recorded camera transform. It never enters the log.
func originals(_ world: SimulatedWorld) throws {
  while let line = readLine() {
    let camera = try JSONDecoder().decode(Pose.self, from: Data(line.utf8))
    let frame = world.render(camera: camera, width: 1920, height: 1080).picture
    guard let rgb = frame.rgb, rgb.count == 1920 * 1080 * 3 else { throw DroneFailure.unsupported }
    try FileHandle.standardOutput.write(contentsOf: Data(rgb))
  }
}

// Same read-noise distribution as DroneTrack/Flights. Apply it at exposure,
// before compression. Re-delivery of one frame must remain byte-identical.
struct Sensor {
  var rng: UInt32 = 502
  mutating func expose(_ input: [UInt8], channels: Int) -> [UInt8] {
    var output = input
    for pixel in stride(from: 0, to: output.count, by: channels) {
      rng = rng &* 1_664_525 &+ 1_013_904_223
      let delta = Int(rng >> 29) - 4
      for i in pixel..<(pixel + channels) {
        output[i] = UInt8(clamping: Int(input[i]) + delta)
      }
    }
    return output
  }
}
