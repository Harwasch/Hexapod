import DroneExplore
import DroneKit
import DroneSimulated
import Foundation

@testable import DroneTrack

// Integer schedule in milliseconds. The aircraft clock advances only at guard ticks.
// Every packet consumes a draw, including packets after a loss within the same IDR.
struct LinkBudget: Codable, Equatable {
  var camera = 30, radio: Int, decode = 8, track: Int, packets: Int, lost: Int
  var received: Int { camera + radio }
  var complete: Int { received + decode + track }

  init(bytes: Int, seed: inout UInt64) {
    func draw() -> Int {
      seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
      return Int(seed >> 32)
    }
    radio = 25 + draw() % 31
    track = 24 + draw() % 17
    packets = (bytes + 1249) / 1250
    lost = 0
    for _ in 0..<packets where draw() % 1000 == 0 { lost += 1 }
  }
}

private final class Codec {
  let child = Process(), send = Pipe(), receive = Pipe()
  let original: FileHandle
  init(_ directory: String, _ python: String, _ script: String) throws {
    let path = directory + "/raw.gray"
    guard FileManager.default.createFile(atPath: path, contents: nil) else {
      throw DroneFailure.unsupported
    }
    original = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
    child.executableURL = URL(fileURLWithPath: python)
    child.arguments = [script, directory]
    child.standardInput = send
    child.standardOutput = receive
    try child.run()
  }

  func read(_ n: Int) throws -> Data {
    var bytes = Data()
    while bytes.count < n {
      guard let more = try receive.fileHandleForReading.read(upToCount: n - bytes.count),
        !more.isEmpty
      else {
        throw DroneFailure.notConnected
      }
      bytes += more
    }
    return bytes
  }

  func roundtrip(_ frame: CameraFrame) throws -> (Int, CameraFrame?) {
    try original.write(contentsOf: Data(frame.luma))
    try send.fileHandleForWriting.write(contentsOf: Data(frame.rgb!))
    let header = try read(5)
    let size = Int(
      header.prefix(4).enumerated().reduce(0) { $0 | (Int($1.element) << (8 * $1.offset)) })
    guard header[4] == 1 else { return (size, nil) }
    var decoded = frame
    decoded.rgb = nil
    decoded.luma = Array(try read(frame.width * frame.height))
    return (size, decoded)
  }

  func finish() throws {
    try original.close()
    try send.fileHandleForWriting.close()
    child.waitUntilExit()
    guard child.terminationStatus == 0 else { throw DroneFailure.notConnected }
  }
}

extension DroneTracker {
  fileprivate var landmarkCount: Int? { mapStats.map { Int($0.landmarks) } }
}

private struct Fix: Encodable {
  let time: Double
  let state: PoseEstimate.State
  let lock: Bool
  let body: Pose?
  let error, bound, sigma: Double?
  let confidence: Double
  let landmarks: Int?
  init(_ estimate: PoseEstimate, _ exposure: Exposure, _ landmarks: Int?) {
    time = estimate.time
    state = estimate.state
    lock = estimate.usableLock
    body = estimate.body
    error = estimate.body.map { ($0.position - exposure.body.position).norm }
    bound = lock ? estimate.positionBound(age: 0) : nil
    sigma = estimate.error.isFinite ? estimate.error : nil
    confidence = estimate.confidence
    self.landmarks = landmarks
  }
}

private struct Picture: Encodable {
  let n: Int
  let time: Double
  let body, camera: Pose
  let flight: Telemetry.Flight
  let glare: Bool
  let link: LinkBudget
  let bytes: Int
  let decoded: Bool
  let direct: Fix
  let rawTelemetry: Telemetry
  var telemetry: Telemetry?
  var fix: Fix?
  var evaluated: Double?
  var phase, reason, action: String?
  var sticks: Sticks?
  var turn: Double?
  var velocity: P?
  var clearance: Bool?
  var landing: Bool?
}

private struct Pending {
  var row: Picture
  var frame: CameraFrame?
  let exposure: Exposure
  let due: Int
}

private struct Outcome: Encodable {
  let tracker = "DroneTracker"
  let seed: UInt64
  let launch: Double?
  let time: Double
  let landed, contact: Bool
  let remaining: Double?
  let coarse, close, landingError: Double
  let surface: Double?
  let last: String
}

// No timestamps from the host. A complete tick and both tracker calls finish before
// another tick can start. Only the delayed decoded stream can influence the aircraft.
final class LossFlight {
  private let site: Site, directory: String
  private let codec: Codec
  private var sensor = Sensor()
  private var seed: UInt64
  private let main = DroneTracker(), raw = DroneTracker()
  private let drone: SimulatedDrone
  private let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  private var guardCore: FlightGuardCore
  private var latest = PoseEstimate(time: 0, state: .searching)
  private var pending = [Pending]()
  private var launch: Double?
  private var plan: Footprint
  private var surface: Surface?
  private let encoder = JSONEncoder()

  init(_ site: Site, directory: String, python: String, script: String) throws {
    self.site = site
    self.directory = directory
    codec = try Codec(directory, python, script)
    seed = site.world.seed
    drone = SimulatedDrone(world: site.world, clock: .virtual)
    guardCore = FlightGuardCore(profile: drone.profile, controls: controls)
    plan = Footprint(site.world)
    surface = site.world.home < 8 ? Surface(site.world) : nil
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
  }

  private func confirm() throws -> Mission {
    let area = Area(site.lot)
    let draft = Mission(
      scan: [area], mayFly: [area], avoid: site.avoid.map { Area($0) },
      launches: [site.world.launch.position], detail: site.world.home == 8 ? .overview : .standard,
      heightLimit: site.world.space.ceiling)
    guard let shown = guardCore.previewMission(draft, at: 0),
      let mission = guardCore.confirmByPersonPress(shown, current: draft, using: controls, at: 0.1)
    else { throw DroneFailure.refused("Site") }
    return mission
  }

  private func capture(_ state: SimulationState, tick: Int, on: isolated DroneExplorer) async throws
  {
    let exposure = state.truth
    var original = exposure.picture().picture
    // Both arms see the same noisy sensor exposure, before encoding.
    let rgb = sensor.expose(original.rgb!, channels: 3)
    original.rgb = rgb
    for i in original.luma.indices {
      let j = i * 3
      let red = 0.299 * Double(rgb[j])
      let green = 0.587 * Double(rgb[j + 1])
      original.luma[i] = UInt8(red + green + 0.114 * Double(rgb[j + 2]))
    }
    let (bytes, decoded) = try codec.roundtrip(original)
    let link = LinkBudget(bytes: bytes, seed: &seed)
    let estimate = await raw.track(original, telemetry: state.telemetry)
    _ = await raw.takeDepth()
    let fix = Fix(estimate, exposure, await raw.landmarkCount)
    let row = Picture(
      n: tick / 2, time: state.now, body: exposure.body, camera: exposure.camera,
      flight: state.flight, glare: exposure.glare, link: link, bytes: bytes,
      decoded: decoded != nil,
      direct: fix, rawTelemetry: state.telemetry)
    var frame = link.lost == 0 ? decoded : nil
    frame?.time = state.now + Double(link.received) / 1000
    pending.append(
      Pending(row: row, frame: frame, exposure: exposure, due: tick + (link.complete + 49) / 50))
    if state.flight == .flying && tick % 6 == 0 {
      plan.observe(exposure)
      surface?.observe(exposure)
    }
  }

  // A read-only geometry diagnostic after a refusal. Never feed a different
  // uncertainty, map answer or alternate decision into the real guard.
  private func tight(_ map: any FreeSpace, _ wish: FlightWish, _ state: SimulationState) -> Bool {
    guard latest.usableLock, let p = latest.body?.position else { return false }
    let profile = drone.profile
    let r = hypot(profile.halfExtents.x, profile.halfExtents.z)
    let box = P(r, profile.halfExtents.y, r) + 0.08
    let age = state.now - min(latest.time, state.telemetry.receivedAt)
    let uncertainty = latest.sweepBound(
      age: age, speed: 0, braking: profile.fullStick?.braking ?? 0, wind: profile.wind)
    let v = wish.velocity
    let direction = v.norm > 0 ? v / v.norm : P(0, 1, 0)
    func fits(_ half: P) -> Bool {
      map.freeTravel(from: p, along: direction, halfExtents: half, limit: 0.001) == 0.001
    }
    return fits(box) && !fits(box + uncertainty)
  }

  private func tick(_ state: SimulationState, _ i: Int, _ explorer: isolated DroneExplorer)
    async throws -> FlightGuardCore.Decision
  {
    var arriving: Picture?
    if let due = pending.first?.due, due == i {
      var item = pending.removeFirst()
      if let frame = item.frame {
        latest = await main.track(frame, telemetry: item.row.telemetry)
        if let depth = await main.takeDepth() { explorer.observe(depth) }
        item.row.fix = Fix(latest, item.exposure, await main.landmarkCount)
      }
      arriving = item.row
    }
    let wish = explorer.wish(pose: latest, telemetry: state.telemetry, now: state.now)
    let map = explorer.freeSpace()
    let decision = guardCore.step(
      now: state.now, wish: wish, pose: latest, telemetry: state.telemetry,
      pictureAt: latest.time, space: map, appAt: state.now,
      command: launch == nil && i >= 20 && latest.usableLock ? .takeOff : .none,
      returnBudget: explorer.currentReturnBudget)
    if var row = arriving {
      row.phase = wish.phase.rawValue
      row.reason = String(describing: decision.reason)
      row.action = String(describing: decision.action)
      row.sticks = decision.sticks
      row.velocity = wish.velocity
      row.turn = wish.turn
      row.landing = decision.landing
      row.clearance = decision.reason == .blocked && tight(map, wish, state)
      row.evaluated = state.now
      try write(row)
    }
    return decision
  }

  private func write(_ row: Picture) throws {
    var data = try encoder.encode(row)
    data.append(10)
    try FileHandle.standardOutput.write(contentsOf: data)
  }

  private func drive(
    _ decision: FlightGuardCore.Decision, at time: Double, on: isolated DroneExplorer
  ) async throws {
    switch decision.action {
    case .takeOff:
      try await drone.takeOff()
      launch = time
    case .land:
      try await drone.land()
      guardCore.landAccepted(at: time)
    case .confirmLanding: try await drone.confirmLanding()
    case .forceLand: try await drone.forceLand()
    case .none: break
    }
    if let pitch = decision.gimbalPitch { try await drone.setGimbal(pitch: pitch) }
    await drone.setSticks(decision.sticks)
  }

  func run(explorer: isolated DroneExplorer = DroneExplorer()) async throws {
    let mission = try confirm()
    let scan = site.spin()
    try await raw.begin(scan: scan.padSpin, profile: drone.profile)
    try await main.begin(scan: scan.padSpin, profile: drone.profile)
    try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
    try explorer.begin(scan: scan, space: site.world.space, profile: drone.profile, resume: nil)
    _ = await drone.connect()
    var state = await drone.advance(by: 0.25)
    var airborne = false
    var last = ""
    for i in 0..<15_000 {
      let done = airborne && state.flight == .grounded || launch == nil && i >= 200
      if !done && i % 2 == 0 { try await capture(state, tick: i, on: explorer) }
      if i % 2 == 1 && !pending.isEmpty {
        pending[pending.count - 1].row.telemetry = state.telemetry
      }
      let decision = try await tick(state, i, explorer)
      if !done {
        last = String(describing: decision.reason)
        try await drive(decision, at: state.now, on: explorer)
      } else if pending.isEmpty {
        break
      }
      state = await drone.advance(by: 0.05)
      airborne = airborne || state.flight != .grounded
    }
    try codec.finish()
    let outcome = Outcome(
      seed: site.world.seed, launch: launch, time: state.now,
      landed: airborne && state.flight == .grounded, contact: state.contact,
      remaining: state.telemetry.batteryPercent, coarse: plan.coarse, close: plan.close,
      landingError: (state.truth.body.position - site.world.launch.position).norm,
      surface: surface?.coverage, last: last)
    try encoder.encode(outcome).write(to: URL(fileURLWithPath: directory + "/outcome.json"))
  }
}

// Retrospective control for legacy wall-clock runs. Preserve the exact camera
// path, frame intervals and HEVC bytes. Supply every IDR once, without a queue.
func replayWall(_ site: Site, directory: String) async throws {
  struct Row: Decodable {
    let id: String?
    let index: Int?
    let time: Double
    let telemetry: Telemetry
  }
  struct Result: Encodable {
    let id: String
    let lock: Bool
  }
  let tracker = DroneTracker()
  try await tracker.begin(scan: site.spin().padSpin, profile: SimulatedWorld.profile)
  let decoder = try Decoder()
  defer { try? decoder.input.fileHandleForWriting.close() }
  let root = URL(fileURLWithPath: directory)
  let lines = try String(contentsOf: root.appendingPathComponent("truth.jsonl"), encoding: .utf8)
  for line in lines.split(separator: "\n") {
    let row = try JSONDecoder().decode(Row.self, from: Data(line.utf8))
    guard let index = row.index else { continue }
    let path = root.appendingPathComponent(String(format: "%05d.hevc", index))
    let unit = VideoUnit(
      codec: .hevc, receivedAt: row.time, keyframe: true, annexB: try Data(contentsOf: path))
    let (id, picture) = try decoder.read(unit)
    guard id == row.id else { throw DroneFailure.refused("Wrong exposure") }
    let pose = await tracker.track(picture, telemetry: row.telemetry)
    _ = await tracker.takeDepth()
    try emit(Result(id: id, lock: pose.usableLock))
  }
}
