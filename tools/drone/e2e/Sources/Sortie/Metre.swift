import DroneKit
import DroneSimulated
import Foundation

/// A second, read-only pass over the saved pre-tick guard. The actuator
/// never sees replay output. Record *every* tick, including holds at 20 Hz.
final class MetreLog {
  private let file: FileHandle
  private let encoder = JSONEncoder()
  private var reference: (y: Double, height: Double, yaw: Double)?
  private var exposure: Exposure?
  init?(_ directory: String) throws {
    guard ProcessInfo.processInfo.environment["SORTIE_METRE"] == "1" else { return nil }
    let path = directory + "/metre.jsonl"
    guard FileManager.default.createFile(atPath: path, contents: nil) else {
      throw DroneFailure.unsupported
    }
    file = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
    encoder.outputFormatting = .sortedKeys
  }

  struct Sample: Encodable {
    let positionWarning = PositionNotice.warning
    let time: Double
    let position, velocity: P
    let yaw: Double
    init(_ e: Exposure) {
      time = e.time
      position = e.body.position
      velocity = e.velocity
      yaw = e.body.headingInMap
    }
  }

  struct Tick: Encodable {
    let positionWarning = PositionNotice.warning
    let n: Int?
    let now: Double
    let truth, capture: Sample?
    let telemetry: Telemetry
    let state: PoseEstimate.State
    let stamp: Double
    let body: Pose?
    let rate: P?
    let velocityError, bound: Double?
    let confidence: Double
    let heading, height: Double?
    let phase: FlightWish.Phase
    let wish: P
    let turn: Double
    let takeOff: Bool
    let action, reason: String
    let sticks: Sticks
    let limit: Double?
    let sweeps: [Sweep]
    let probes: [Probe]
    let profile: Parameters
  }

  // A long requested stop can be disallowed by the speed cap alone.
  // Inspect the map on exactly the directions that did return translation.
  struct Probe: Encodable {
    let positionWarning = PositionNotice.warning
    let index: Int
    let cap: Double
    let asked: Double
    let actual: Double
    let sweeps: [Sweep]
  }

  static func probes(_ input: GuardInputs, _ options: OptionsAudit?, _ brake: Double) throws
    -> [Probe]
  {
    guard let options, let stick = input.profile.fullStick else { return [] }
    let age = input.now - min(input.pose.time, input.telemetry.receivedAt)
    let a = brake * (0.35 + age)
    let speed = sqrt(a * a + 2 * brake * 0.5) - a
    return try options.starts[2].map { i in
      let tap = Recorder(input.map)
      let r = input.replay(
        .init(phase: .explore, velocity: options.rays[i] * speed), recording: tap)
      let calls = tap.calls.withLock { $0 }
      let s = r.sticks
      let v = P(s.right * stick.right, s.up * stick.up, -s.forward * stick.forward).norm
      guard let limit = calls.limit, v > 0, r.reason == .explorer else {
        throw DroneFailure.refused("Invalid probe replay")
      }
      return Probe(
        index: i, cap: min(input.profile.speedCap, limit), asked: speed, actual: v,
        sweeps: calls.sweeps)
    }
  }

  struct Parameters: Encodable {
    let body: P
    let wind, brake, cap, rise: Double
    let breeze: P
  }

  func append(
    _ input: GuardInputs, wish: FlightWish, decision: FlightGuardCore.Decision,
    options: OptionsAudit?, truth: Exposure, n: Int?, received: Exposure?
  ) throws {
    if let received { exposure = received }
    let tap = Recorder(input.map)
    let pose = input.pose
    guard pose.source == .camera, input.replay(wish, recording: tap) == decision,
      let stick = input.profile.fullStick, let brake = stick.braking,
      let rise = stick.takeOffExcursion
    else { throw DroneFailure.refused("Metre replay or profile mismatch") }
    let calls = tap.calls.withLock { $0 }
    let t = input.telemetry
    if decision.action == .takeOff, let body = pose.body, let h = t.height, let yaw = t.attitude?.y
    {
      reference = (body.position.y, h, body.headingInMap - yaw)
    }
    let sample = Tick(
      n: n, now: input.now, truth: Sample(truth), capture: exposure.map(Sample.init),
      telemetry: t, state: pose.state, stamp: pose.time, body: pose.body, rate: pose.velocity,
      velocityError: pose.usableLock ? pose.velocityError : nil,
      bound: pose.usableLock ? pose.positionBound(age: 0) : nil, confidence: pose.confidence,
      heading: reference.flatMap { ref in t.attitude.map { $0.y + ref.yaw } },
      height: reference.flatMap { ref in t.height.map { ref.y + $0 - ref.height } },
      phase: wish.phase, wish: wish.velocity, turn: wish.turn, takeOff: input.command == .takeOff,
      action: String(describing: decision.action), reason: String(describing: decision.reason),
      sticks: decision.sticks,
      limit: calls.limit, sweeps: calls.sweeps, probes: try Self.probes(input, options, brake),
      profile: Parameters(
        body: input.profile.halfExtents,
        wind: input.profile.wind, brake: brake, cap: input.profile.speedCap, rise: rise,
        breeze: truth.world.wind))
    var bytes = try encoder.encode(sample)
    bytes.append(10)
    try file.write(contentsOf: bytes)
  }
}
