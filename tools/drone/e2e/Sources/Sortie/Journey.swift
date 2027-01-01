import Capture
import DroneExplore
import DroneKit
import DroneMission
import DroneSimulated
import Foundation

/// Only the two recorded model choices are replayed. The polygon, prices and
/// identities come from this flight. No external reply grants flight permission.
struct Script: Codable {
  var instruction, direction: String
  var latency: Double

  func draft(_ site: Site) throws -> Mission {
    struct Reply: Encodable {
      var scan: [AreaProposal]
      var heightLimit: Double
      let order = ["lot"], avoid = [AreaProposal](), detail = "standard"
    }
    let north = site.north
    let side: SIMD2<Double>
    switch (instruction, direction) {
    case ("Do the west half of the parcel", "W"): side = [north.y, -north.x]
    case ("Cover the south side of the property", "S"): side = -north
    default: throw DroneFailure.refused("No recorded selection")
    }
    let lot = site.lot
    let p = lot.outline
    let centre = (p[0] + p[2]) / 2
    var ring = [SIMD2<Double>]()
    for (a, b) in zip(p, p.dropFirst() + [p[0]]) {
      let x = ((a - centre) * side).sum()
      let y = ((b - centre) * side).sum()
      if x >= 0 { ring.append(a) }
      if x * y < 0 { ring.append(a + (b - a) * (x / (x - y))) }
    }
    let target = AreaProposal(
      id: lot.id, name: lot.name, source: lot.source, outline: ring, error: lot.error)
    let ceiling = site.world.space.ceiling
    let data = try JSONEncoder().encode(Reply(scan: [target], heightLimit: ceiling))
    let proposal = try JSONDecoder().decode(MissionProposal.self, from: data)
    guard site.covers(ring), latency.isFinite, (0..<8).contains(latency),
      let draft = proposal.draft(
        held: [lot], mayFly: [lot], avoid: site.avoid,
        launches: [site.world.launch.position], maximumY: ceiling)
    else { throw DroneFailure.refused("Unconfirmed outline") }
    return draft
  }
}

final class Journey {
  private struct Registered: Codable {
    let n: Int
    let pose: Pose
    let lens: Lens
    let bound: Double
  }

  private let directory: URL
  private let script: Script
  private let events, poses: FileHandle
  private let encoder = JSONEncoder()
  private var changes = MissionEvents()
  private var guide: MissionGuide!
  private var preview: MissionPreview?
  private var answered = false
  private var launch = P.zero
  private var active = false
  private var waiting = [String]()

  init?(_ folder: String) throws {
    guard let path = ProcessInfo.processInfo.environment["SORTIE_STORY"] else { return nil }
    directory = URL(fileURLWithPath: folder)
    script = try JSONDecoder().decode(
      Script.self, from: Data(contentsOf: URL(fileURLWithPath: path)))
    func file(_ name: String) throws -> FileHandle {
      let url = URL(fileURLWithPath: folder).appendingPathComponent(name)
      try Data().write(to: url, options: .withoutOverwriting)
      return try FileHandle(forWritingTo: url)
    }
    events = try file("events.jsonl")
    poses = try file("poses.jsonl")
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
  }

  private func log(_ event: some Encodable, to file: FileHandle? = nil) throws {
    try (file ?? events).write(contentsOf: encoder.encode(event) + Data([10]))
  }

  func draft(_ site: Site) throws -> Mission { try script.draft(site) }

  func begin(_ mission: Mission, site: Site, spin: SpinScan, profile: DroneProfile) throws {
    struct Box: Encodable {
      var low, high: P
      var finish: String
    }
    struct Scene: Encodable {
      let script: Script
      let layout: Int
      let seed: UInt64
      let mission: Mission
      let boxes: [Box]
      let spin: [Pose]
      let simulated = true, tracker = "real DroneTracker", confirmation = "scripted person press"
    }
    launch = spin.launch.position
    guide = MissionGuide(mission: mission, halfExtents: profile.halfExtents)
    let boxes = site.world.boxes.map {
      Box(low: $0.low, high: $0.high, finish: String(describing: $0.finish))
    }
    let scene = Scene(
      script: script, layout: site.world.home, seed: site.world.seed, mission: mission,
      boxes: boxes, spin: spin.keyframes.map { $0.depth.camera })
    try encoder.encode(scene).write(to: directory.appendingPathComponent("scene.json"))
  }

  // Simulation truth stays in the film log. It never enters poses.jsonl.
  func picture(_ n: Int, state: SimulationState, bytes: Int, delivered: Bool) throws {
    struct Shot: Encodable {
      let n: Int, time: Double, body: Pose, flight: Telemetry.Flight, battery: Double?, bytes: Int,
        delivered: Bool
    }
    try log(
      Shot(
        n: n, time: state.now, body: state.truth.body, flight: state.flight,
        battery: state.telemetry.batteryPercent, bytes: bytes, delivered: delivered))
  }

  func register(_ n: Int, frame: CameraFrame, pose: PoseEstimate, telemetry: Telemetry?) throws {
    guard telemetry?.flight == .flying, FlightSample.registered(pose, frame: frame),
      pose.source == .camera, let camera = pose.camera, frame.lens.calibrated,
      camera.position.indices.allSatisfy({ abs(camera.position[$0]) < 10000 }),
      (0.999...1.001).contains((camera.rotation * camera.rotation).sum()),
      (0..<0.30).contains(pose.positionBound(age: 0))
    else { return }
    try log(
      Registered(n: n, pose: camera, lens: frame.lens, bound: pose.positionBound(age: 0)), to: poses
    )
  }

  func update(
    _ tick: Int, now: Double, telemetry: Telemetry, pose: PoseEstimate, landing: Bool,
    order: PhoneOrder, explorer: isolated DroneExplorer, core: inout FlightGuardCore,
    controls: MissionControls
  ) throws -> Mission? {
    struct MapFrame: Encodable {
      let time, step: Double
      let cells: [[Double]]
    }
    struct Change: Encodable { let time: Double, action: String, target: AreaProposal? }
    let flying = !landing && telemetry.flight == .flying && pose.usableLock
    if active && !flying {
      guide.update(phase: landing ? .landing : .fault, areas: [], batteryPercent: 0, now: now)
      if preview != nil { try log(Change(time: now, action: "withdraw", target: nil)) }
      preview = nil
      active = false
    }
    guard tick % 10 == 0 else { return nil }
    let map = explorer.missionMap()
    if tick % 20 == 0 {
      try log(
        MapFrame(
          time: now, step: map.step,
          cells: map.cells.map {
            [Double($0.x), Double($0.z), $0.lower, $0.upper, $0.coverage]
          }))
    }
    guard flying, !answered else { return nil }
    active = true
    var remaining = 0.0
    if case .seconds(let seconds) = order.budget, seconds.isFinite, seconds >= 0 {
      remaining = max(0, (telemetry.batteryPercent ?? 0) - 20 - seconds / 7.2)
    }
    let areas = [0, 1].flatMap { Neighbour.nearby(map, launch: launch, leg: $0) }
    guide.update(phase: .flying, areas: areas, batteryPercent: remaining, now: now)
    if preview != nil && guide.question == nil {
      preview = nil
      try log(Change(time: now, action: "withdraw", target: nil))
    }
    for event in changes.changes(areas, mission: guide.mission, now: now, batteryPercent: remaining)
    {
      if case .adjacent(let id) = event { waiting.append(id) }
    }
    if guide.pending == nil && guide.question == nil {
      for id in waiting {
        if guide.observe(.adjacent(id), now: now, online: true) != nil { break }
      }
    }
    if let request = guide.pending, now - request.time >= script.latency,
      case .adjacent(let id) = request.event
    {
      struct Answer: Encodable {
        let action = "ask"
        let ids: [String]
      }
      guide.receive(try encoder.encode(Answer(ids: [id])), for: request.id, now: now)
    }
    guard let q = guide.question else { return nil }
    let addition = guide.mission.proposingAddition(q.target.area)
    guard let shown = preview else {
      preview = core.previewMission(addition, at: now)
      if preview != nil { try log(Change(time: now, action: "ask", target: q.target.area)) }
      return nil
    }
    guard now - q.askedAt >= 3 else { return nil }
    preview = nil
    guard core.confirmByPersonPress(shown, current: addition, using: controls, at: now) != nil
    else {
      try log(Change(time: now, action: "withdraw", target: nil))
      return nil
    }
    guard guide.personPressed(.init(questionID: q.id, choice: .scan), now: now),
      let mission = guide.explorationMission
    else {
      core.withdrawArea(q.target.id)
      try log(Change(time: now, action: "withdraw", target: nil))
      return nil
    }
    answered = true
    try log(Change(time: now, action: "scan", target: q.target.area))
    return mission
  }

  static func pack(_ path: String, archive: String) throws {
    let root = URL(fileURLWithPath: path)
    let bundle = root.appendingPathComponent("bundle")
    let writer = try CaptureBundleWriter(directory: bundle, device: "Simulated Neo 2")
    try FileManager.default.moveItem(
      at: root.appendingPathComponent("rgb.mov"), to: bundle.appendingPathComponent("rgb.mov"))
    let rows = try Data(contentsOf: root.appendingPathComponent("poses.jsonl")).split(separator: 10)
    var first = 0
    var last = -1
    for (i, row) in rows.enumerated() {
      let item = try JSONDecoder().decode(Registered.self, from: Data(row))
      guard item.n > last, (0..<0.30).contains(item.bound) else { throw CaptureError.invalidFrame }
      if i == 0 { first = item.n }
      last = item.n
      let p = item.pose
      let l = item.lens
      let a = p.rotate(P(1, 0, 0))
      let b = p.rotate(P(0, 1, 0))
      let c = p.rotate(P(0, 0, 1))
      let d = p.position
      try writer.append(
        CaptureFrame(
          index: i, timestamp: Double(item.n - first) / 10,
          transform: [a.x, b.x, c.x, d.x, a.y, b.y, c.y, d.y, a.z, b.z, c.z, d.z, 0, 0, 0, 1],
          intrinsics: [480 * l.fx, 0, 480 * l.cx, 0, 270 * l.fy, 270 * l.cy, 0, 0, 1],
          imageWidth: 480, imageHeight: 270, trackingState: "normal"))
    }
    _ = try writer.finish()
    let url = root.appendingPathComponent(archive)
    try CaptureArchive.write(bundle: bundle, to: url)
    _ = try CaptureArchive.readManifest(from: url)
  }
}
