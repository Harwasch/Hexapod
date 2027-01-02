import DroneExplore
import DroneMission
import DroneSimulated
import DroneTrack
import Foundation

@testable import DroneKit

@main struct Sortie {
  static func main() async {
    do { try await run() } catch {
      FileHandle.standardError.write(Data("Sortie: \(error)\n".utf8))
      exit(1)
    }
  }

  static func run() async throws {
    let args = CommandLine.arguments
    if args.count == 5, args[1] == "pads", let seed = UInt64(args[3]),
      let setup = PadStudy.Setup(rawValue: args[4])
    {
      try await PadStudy(site: args[2], seed: seed, setup: setup).measure(DroneTracker())
      return
    }
    let site = try Site(args[2], fixture: Fixtures.world(args[2]))
    switch args[1] {
    case "metre-fit": try Fixtures.check(args[3])
    case "metre-geometry": try MetreGeometry(site.world, step: Double(args[3]) ?? 0).run()
    case "metre-path":
      try await MetrePath(site).measure(site, directory: args[3], python: args[4], script: args[5])
    case "control":
      try await control(site, scenario: site.passage, input: args[3], without: args[4])
    case "wall": try await replayWall(site, directory: args[3])
    case "loss":
      try await LossFlight.fly(Stage(site), directory: args[3], python: args[4], script: args[5])
    case "spin": try exportSpin(site)
    case "originals": try originals(site.world)
    case "world": try await simulate(Stage(site))
    case "plan":
      try emit(
        MissionBody(
          scanID: UUID(uuidString: args[3])!, instruction: args[4],
          candidates: [.init(area: site.lot)], phoneNorth: site.north,
          heightLimit: site.world.space.ceiling))
    case "phone":
      try await fly(site, directory: URL(fileURLWithPath: args[3]), duration: Double(args[4])!)
    default: throw DroneFailure.unsupported
    }
  }
}

func now() -> Double { ProcessInfo.processInfo.systemUptime }

extension WebAnswer {
  func validated(for question: MissionQuestion, leg current: Int) -> MissionAnswer? {
    guard current == leg, question.id == questionId, shown == question.target.area else {
      return nil
    }
    return MissionAnswer(questionID: questionId, choice: choice)
  }
}

struct Sample: Encodable {
  let positionWarning = PositionNotice.warning
  let tracker = "DroneTracker"
  let id: String
  let telemetry: Telemetry
  let time: Double
  let state: PoseEstimate.State
  let body, camera: Pose?
  let bound: Double?
  let wish: FlightWish.Phase
  let reason, screen: String
  let coverage: Double
  let question: MissionQuestion?
  let depth: [Float]?
  let width, height: Int?
}

struct RecordingWindow {
  private var start: Double?

  mutating func observe(_ sample: Telemetry) {
    if sample.recording == true {
      start = start ?? sample.receivedAt
    } else {
      start = nil
    }
  }

  func includes(_ time: Double) -> Bool {
    guard let start else { return false }
    return time.isFinite && start <= time
  }
}

actor Receiver {
  private var window = RecordingWindow()
  func recorded(_ time: Double) -> Bool { window.includes(time) }
  var telemetry: Telemetry?
  var unit: VideoUnit?
  var ready = false
  private var flow = DroneFlow()

  init() {
    flow.start()
    flow.mapped()
    flow.pair()
  }

  func slide() -> Bool { flow.slide(1, now: now()) }
  func refused() { flow.refused() }
  func screen(
    _ pose: PoseEstimate, _ phase: FlightWish.Phase,
    _ decision: FlightGuardCore.Decision?
  ) -> String {
    flow.tracked(pose, phase: phase, now: now())
    if let decision {
      flow.heed(landing: decision.landing, needsHelp: decision.needsHelp, now: now())
    }
    return String(describing: flow.stage)
  }
  func reconnect() {
    unit = nil
    telemetry = nil
    window = RecordingWindow()
    flow.pair()
  }
  func landed() -> Bool { flow.landed(now: now()) }
  func accept(_ event: DroneEvent, _ guardrail: FlightGuard) async {
    switch event {
    case .link(let link):
      flow.link(link)
      ready = link == .ready
      if ready { flow.placed() }
      print(link)
    case .telemetry(let sample):
      flow.receive(sample, now: now())
      window.observe(sample)
      telemetry = sample
      await guardrail.observe(sample)
    case .video(let unit): self.unit = unit
    }
  }
  func next() -> (VideoUnit, Telemetry)? {
    guard ready, let unit, let telemetry else { return nil }
    self.unit = nil
    return (unit, telemetry)
  }
}

// The decoder sees the actual access unit emitted by Neo2Drone. It returns a
// picture ID for matching USB frames and a single plane of decoded luma.
struct Decoder {
  let process = Process()
  let input = Pipe(), output = Pipe()
  init() throws {
    process.executableURL = URL(fileURLWithPath: CommandLine.arguments[5])
    process.arguments = [CommandLine.arguments[6], "decode-ready"]
    process.standardInput = input
    process.standardOutput = output
    try process.run()
    // Load the codec before the aircraft starts sending watchdog-bound packets.
    guard try output.fileHandleForReading.read(upToCount: 1) == Data([1]) else {
      throw DroneFailure.notConnected
    }
  }
  func read(_ unit: VideoUnit) throws -> (String, CameraFrame) {
    var size = UInt32(unit.annexB.count).littleEndian
    try input.fileHandleForWriting.write(contentsOf: withUnsafeBytes(of: &size) { Data($0) })
    try input.fileHandleForWriting.write(contentsOf: unit.annexB)
    let n = 480 * 270 + 64
    guard let data = try output.fileHandleForReading.read(upToCount: n), !data.isEmpty else {
      throw DroneFailure.notConnected
    }
    var bytes = data
    while bytes.count < n {
      guard let more = try output.fileHandleForReading.read(upToCount: n - bytes.count),
        !more.isEmpty
      else { throw DroneFailure.notConnected }
      bytes += more
    }
    return (
      String(decoding: bytes.prefix(64), as: UTF8.self),
      CameraFrame(
        time: unit.receivedAt, width: 480, height: 270,
        luma: Array(bytes.dropFirst(64)), lens: SimulatedWorld.lens)
    )
  }
}

// Keep the proposed view in frame while the person is choosing. The pilot
// still evaluates the live pose, map and reserve. Never delay a return.
func framing(_ route: FlightWish, waiting: Bool) -> FlightWish {
  if waiting && (route.phase == .turn || route.phase == .explore) {
    return FlightWish(phase: .hover)
  }
  return route
}

func fly(_ site: Site, directory dir: URL, duration: Double) async throws {
  func file(_ name: String) -> URL { dir.appendingPathComponent(name) }
  let proposal = try JSONDecoder().decode(
    MissionProposal.self, from: Data(contentsOf: file("proposal.json")))
  let world = site.world
  let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
  let aircraft = Neo2Drone(loopbackBLE: Socket(), loopbackUDP: Socket())
  let pilot = FlightGuard(drone: aircraft, controls: controls)
  let leg = Int(CommandLine.arguments[8])!
  let held = FlightSite(
    held: [site.lot], mayFly: [site.lot], avoid: site.avoid,
    ceiling: world.space.ceiling, phoneNorth: site.north)
  guard proposal.scan.allSatisfy({ site.covers($0.outline) }),
    var plan = FlightPlan(proposal, site: held)
  else { throw DroneFailure.refused("Target") }
  plan.launches = [world.launch.position]
  if leg > 0 {
    let previous = try JSONDecoder().decode(
      Mission.self, from: Data(contentsOf: file("previous.json")))
    guard previous.isConfirmed, previous.launches == plan.launches,
      previous.scan.allSatisfy({ site.covers($0.outline) }),
      previous.avoid.map(\.proposal) == plan.avoid, previous.heightLimit == plan.height
    else { throw DroneFailure.refused("Previous mission") }
    plan = FlightPlan(
      after: previous, next: previous.scan.map(\.id), site: held, leg: leg, launch: nil)
  }
  let draft = plan.draft
  guard
    let preview = await pilot.previewMission(draft),
    let mission = await pilot.confirmByPersonPress(preview, current: draft, using: controls)
  else { throw DroneFailure.refused("Outline") }
  try JSONEncoder().encode(mission).write(to: file("confirmed.json"), options: .atomic)
  var talk = FlightTalk(mission, halfExtents: aircraft.profile.halfExtents)
  var offer: ShownMission?
  let scan = site.spin()
  let tracker = DroneTracker()
  let explorer = DroneExplorer()
  try await tracker.begin(scan: scan.padSpin, profile: aircraft.profile)
  try await explorer.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  let resume = file("resume")
  try await explorer.begin(
    scan: scan, space: world.space, profile: aircraft.profile,
    resume: FileManager.default.fileExists(atPath: resume.path) ? try Data(contentsOf: resume) : nil
  )
  let decoder = try Decoder()
  defer { try? decoder.input.fileHandleForWriting.close() }
  let feed = Receiver()
  let reader = Task {
    // An unresolved flight stays on the adapter's own recovery stream.
    // After it closes, ask the same powered peer for fresh ground evidence.
    for attempt in 0...2 {
      if attempt > 0 {
        try? await Task.sleep(for: .milliseconds(300))
        guard !Task.isCancelled else { return }
        await feed.reconnect()
      }
      for await event in await aircraft.connect() { await feed.accept(event, pilot) }
    }
  }
  defer { reader.cancel() }
  let start = now()
  var launched = false
  var recording = false
  var stopping = false
  var end = start + 16
  var finish = Double.infinity
  var count = 0
  var checked = false
  var delivered = false
  var spent: String?
  while now() < end {
    if await pilot.decision?.landed == true, await feed.landed() {
      try await aircraft.disconnect()
      reader.cancel()
      try await explorer.saved().write(to: file("checkpoint"), options: .atomic)
      print("Simulated touchdown")
      return
    }
    if !stopping && now() >= finish {
      stopping = true
      await pilot.stop()
    }
    guard let (unit, telemetry) = await feed.next() else {
      try await Task.sleep(for: .milliseconds(5))
      continue
    }
    let (id, frame) = try decoder.read(unit)
    let pose = await tracker.track(frame, telemetry: telemetry)
    let depth = FlightSample.registeredDepth(await tracker.takeDepth(), pose: pose, frame: frame)
    if let depth { await explorer.observe(depth) }
    let route = await explorer.wish(pose: pose, telemetry: telemetry, now: now())
    let wish = framing(
      route, waiting: !checked || talk.guide.question != nil || talk.guide.pending != nil)
    await pilot.update(
      wish: wish, pose: pose, pictureAt: frame.time,
      space: explorer.freeSpace(), returnBudget: explorer.returnBudget())
    let decision = await pilot.decision
    if !launched, await pilot.readyForTakeOff || (count % 20 == 19 && pose.usableLock),
      await feed.slide()
    {
      do {
        try await pilot.takeOff()
        launched = true
        // Allow a complete return turn, protected hover and descent before
        // the harness gives up observing. FlightGuard owns every deadline.
        end = now() + duration + 45
      } catch DroneFailure.refused(let reason) {
        await feed.refused()
        print("Guard refused", reason)
      }
    }
    if telemetry.flight == .flying, decision?.landing == false, pose.usableLock, !stopping {
      if !recording {
        try await pilot.setRecording(true)
        recording = true
        finish = now() + duration
      }
      // A delayed video packet can precede the first recording status even
      // when the latest telemetry says recording. Don't offer that picture.
      if !checked, await feed.recorded(frame.time) {
        checked = true
        let map = await explorer.missionMap()
        let areas = Neighbour.nearby(map, launch: scan.launch.position, leg: leg)
        print(
          "Measured cells", map.cells.count, "eligible",
          areas.filter {
            mission.containsTarget($0.area, halfExtents: aircraft.profile.halfExtents)
          }.count)
        let remaining = max(
          0, (telemetry.batteryPercent ?? 0) - 20 - (await explorer.returnSeconds) / 7.2)
        let requests = talk.update(
          .explore, areas: areas, battery: remaining, now: now(), online: true)
        if let request = requests.first, let scanID = UUID(uuidString: CommandLine.arguments[7]) {
          let body = MissionBody(scanID: scanID, request: request, mission: mission)
          try JSONEncoder().encode(body).write(to: file("advice.json"), options: .atomic)
        }
        print("Found", areas.count, "requests", requests.count)
      }
      if let pending = talk.guide.pending, let reply = try? Data(contentsOf: file("reply.json")) {
        talk.receive(reply, for: pending.id, now: now())
        delivered = true
      }
      talk.tick(.explore, now: now())
      if let q = talk.guide.question, q.id != spent {
        let addition = mission.proposingAddition(q.target.area)
        if offer == nil {
          offer = await pilot.previewMission(addition)
        }
        if let shown = offer, let data = try? Data(contentsOf: file("answer.json")),
          let receipt = try? JSONDecoder().decode(WebAnswer.self, from: data),
          let answer = receipt.validated(for: q, leg: leg), answer.choice == .scan
        {
          offer = nil
          spent = q.id
          if let approved = await pilot.confirmByPersonPress(
            shown, current: addition, using: controls)
          {
            if await pilot.decision?.landing == false, talk.press(answer, now: now()),
              let changed = talk.guide.explorationMission
            {
              try await explorer.configure(mission: changed, aircraftCeiling: 15, legalCeiling: 12)
              try JSONEncoder().encode(approved).write(to: file("answered.json"), options: .atomic)
            } else {
              await pilot.withdrawArea(q.target.id)
              print("Stale question")
            }
          } else {
            print("Guard refused question")
          }
        }
      }
    } else if recording {
      _ = talk.update(.lost, areas: [], battery: 0, now: now(), online: false)
      offer = nil
    }
    if delivered && FileManager.default.fileExists(atPath: file("hostile").path) {
      guard talk.guide.mission == mission else { throw DroneFailure.refused("Mission changed") }
      try JSONEncoder().encode(talk.guide.mission).write(
        to: file("unchanged.json"), options: .atomic)
    }
    let sample = Sample(
      id: id, telemetry: telemetry, time: pose.time, state: pose.state,
      body: pose.body, camera: pose.camera,
      bound: pose.usableLock ? pose.positionBound(age: 0) : nil,
      wish: wish.phase, reason: String(describing: decision?.reason ?? .locked),
      screen: await feed.screen(pose, wish.phase, decision),
      coverage: await explorer.progress().coverage,
      question: offer == nil ? nil : talk.guide.question,
      depth: depth?.metres, width: depth?.width, height: depth?.height)
    if count % 8 == 0 {
      print(
        count, telemetry.flight, pose.state, pose.error, sample.reason, wish.phase,
        pose.body?.position ?? .zero)
    }
    try JSONEncoder().encode(sample).write(
      to: file(String(format: "%05d.json", count)), options: .atomic)
    count += 1
  }
  if !launched { throw DroneFailure.refused("Launch never became ready") }
  await pilot.stop()
  throw DroneFailure.timedOut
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
    let positionWarning = PositionNotice.warning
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
