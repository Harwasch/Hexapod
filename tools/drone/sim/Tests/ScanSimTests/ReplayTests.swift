import DroneExplore
import DroneKit
import DroneSimulated
import DroneTrack
import Foundation
import Testing

@testable import ScanSim

private struct Recorded: Decodable {
  struct Fix: Decodable {
    let time, confidence: Double
    let body: Pose?
    let lock: Bool
    let sigma: Double?
  }
  let time, evaluated: Double
  let n: Int
  let rawTelemetry, telemetry: Telemetry
  let body: Pose
  let flight: Telemetry.Flight
  let fix: Fix?
  let phase: String
  let velocity: P
  let turn: Double
}

private struct Tape: Sendable {
  // F recorded the 2026-12-31 replay with the original simulated body.
  // Its pad reference and fixed handset pictures precede the Neo 2 outline.
  static var profile: DroneProfile {
    var profile = SimulatedWorld.profile
    profile.halfExtents = P(0.14, 0.06, 0.14)
    return profile
  }
  let scan: SpinScan
  var rows: [(Recorded, PoseEstimate, DepthView?)] = []

  func mission() throws -> Mission {
    let world = SimulatedWorld(home: 1, seed: 2)
    let area = Area(
      AreaProposal(
        id: "lot", name: "Home", source: .parcel, outline: world.space.outline, error: 0.1))
    let draft = Mission(
      scan: [area], mayFly: [area], launches: [scan.launch.position], detail: .standard,
      heightLimit: world.space.ceiling)
    let controls = MissionControls(aircraftCeiling: 15, legalCeiling: 12, tieError: 0)
    var core = FlightGuardCore(profile: Tape.profile, controls: controls)
    guard let shown = core.previewMission(draft, at: 0),
      let mission = core.confirmByPersonPress(shown, current: draft, using: controls, at: 0.1)
    else {
      throw DroneFailure.refused("Replay mission")
    }
    return mission
  }
}

// F stores decoded luma and fixes but omits the depth. Recreate the latter
// exactly once. Reject any drift from the recorded tracker before comparing.
private func load(_ tracker: isolated DroneTracker, folder: URL) throws -> Tape {
  let pixels = try Data(
    contentsOf: folder.appendingPathComponent("home/decoded.gray"), options: .mappedIfSafe)
  let lines = try Data(contentsOf: folder.appendingPathComponent("home.jsonl")).split(separator: 10)
  let stride = 480 * 270
  guard pixels.count == lines.count * stride else { throw DroneFailure.refused("Replay length") }
  let world = SimulatedWorld(home: 1, seed: 2)
  var launch = world.launch
  launch.position.y = Tape.profile.halfExtents.y
  var tape = Tape(scan: CameraControl.scan(world, recordedPad: launch))
  var pad = tape.scan
  pad.keyframes.removeAll { $0.depth.positionBound != 0 }
  try tracker.begin(scan: pad, profile: Tape.profile)
  var pose = PoseEstimate(time: 0, state: .searching)
  for (i, line) in lines.enumerated() {
    let row = try JSONDecoder().decode(Recorded.self, from: line)
    guard row.n == i, abs(row.time - 0.25 - Double(i) * 0.1) < 1e-6 else {
      throw DroneFailure.refused("Replay order")
    }
    var depth: DepthView?
    if let fix = row.fix {
      let frame = CameraFrame(
        time: fix.time, width: 480, height: 270, luma: Array(pixels[i * stride..<(i + 1) * stride]),
        lens: SimulatedWorld.lens)
      pose = tracker.track(frame, telemetry: row.telemetry)
      depth = tracker.takeDepth()
      guard pose.time == fix.time, pose.usableLock == fix.lock, pose.body == fix.body,
        pose.confidence == fix.confidence, fix.sigma == nil || fix.sigma == pose.error
      else {
        throw DroneFailure.refused("DroneTracker drift at picture \(i) \(pose) \(fix)")
      }
    }
    tape.rows.append((row, pose, depth))
  }
  return tape
}

// The control must issue the actual recorded commands. Disabling the new
// steering alone still leaves today's map, return budget and pad logic.
private protocol ReplayPilot: Actor {
  func begin(scan: SpinScan, space: ScanSpace, profile: DroneProfile, resume: Data?) throws
  func observe(_ depth: DepthView)
  func wish(pose: PoseEstimate, telemetry: Telemetry, now: Double) -> FlightWish
  var goalPosition: SIMD3<Double>? { get }
  var seekingLock: Bool { get }
}
extension DroneExplore.DroneExplorer: ReplayPilot {}
#if canImport(RecordedExplorer)
  import RecordedExplorer
  extension RecordedExplorer.DroneExplorer: ReplayPilot {}
  private typealias Control = RecordedExplorer.DroneExplorer
#else
  private typealias Control = DroneExplore.DroneExplorer
#endif

private func measure(_ explorer: isolated some ReplayPilot, tape: Tape, baseline: Bool) throws
  -> MotionCounts
{
  try explorer.begin(
    scan: tape.scan, space: SimulatedWorld(home: 1, seed: 2).space, profile: Tape.profile,
    resume: nil)
  var index = 0
  var pose = PoseEstimate(time: 0, state: .searching)
  var counter = MotionCounter()
  var mismatches = 0
  for tick in 0..<(2 * tape.rows.count + 4) where index < tape.rows.count {
    let telemetry = tape.rows[min(tick / 2, tape.rows.count - 1)].0
    let t = tick.isMultiple(of: 2) ? telemetry.rawTelemetry : telemetry.telemetry
    let (row, fix, depth) = tape.rows[index]
    let now = 0.25 + Double(tick) * 0.05
    let arrived = abs(now - row.evaluated) < 1e-6
    if arrived {
      pose = fix
      if let depth { explorer.observe(depth) }
      index += 1
    }
    let wish = explorer.wish(pose: pose, telemetry: t, now: arrived ? row.evaluated : now)
    guard arrived, row.flight == .flying else { continue }
    if wish.phase.rawValue != row.phase || wish.velocity != row.velocity || wish.turn != row.turn {
      mismatches += 1
    }
    counter.record(
      wish, goal: explorer.goalPosition, seekingLock: explorer.seekingLock, at: row.body.position,
      dt: 0.1)
  }
  #expect(index == tape.rows.count)
  if baseline { #expect(mismatches == 0) }
  return counter.counts
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["SCAN_REPLAY"] != nil))
func recordedHome() async throws {
  let folder = URL(
    fileURLWithPath: try #require(ProcessInfo.processInfo.environment["SCAN_REPLAY"]))
  let tape = try await load(DroneTracker(), folder: folder)
  let depths = tape.rows.filter { $0.2 != nil }.count
  print("DroneTracker replay", tape.rows.count, "pictures", depths, "depth frames")
  #expect(tape.rows.count == 1675 && depths == 8)
  let control = Control(trackerAware: false)
  let current = DroneExplore.DroneExplorer()
  let mission = try tape.mission()
  try await control.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  try await current.configure(mission: mission, aircraftCeiling: 15, legalCeiling: 12)
  let scores = [
    try await measure(control, tape: tape, baseline: true),
    try await measure(current, tape: tape, baseline: false),
  ]
  print("DroneTracker replay baseline", scores[0])
  print("DroneTracker replay landmarks", scores[1])
  #expect(scores[0].flown == scores[1].flown)
  #expect(scores[0].turns == 1022 && scores[0].goalChanges == 294 && scores[0].reversals == 292)
  #expect(scores[1].turns < scores[0].turns && scores[1].goalChanges < scores[0].goalChanges)
  #expect(scores[1].reversals < scores[0].reversals)
  #expect(scores[1].requested > 0)
}

@Test func translationWhileTurningIsOneActionEvenAcrossAChangeOfGoal() {
  var counter = MotionCounter()
  let moving = FlightWish(phase: .explore, velocity: P(1, 0, 0), turn: 0.1, gimbalPitch: 0)
  counter.record(moving, goal: .zero, at: .zero, dt: 0.1)
  counter.record(
    .init(phase: .turn, turn: 0.2, gimbalPitch: -0.1), goal: P(1, 0, 0), at: P(0.04, 0, 0), dt: 0.1)
  counter.record(.init(phase: .hover), goal: nil, at: P(0.04, 0, 0), dt: 0.1)
  counter.record(moving, goal: P(1, 0, 0), at: P(0.04, 0, 0), dt: 0.1)
  let result = counter.counts
  #expect(result.actions == 2 && result.turns == 3 && result.movingTurns == 2)
  #expect(result.goalChanges == 1 && result.reversals == 1)
  #expect(result.flown == 0.04 && result.requested == 0.2)
}
