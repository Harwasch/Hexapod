import DroneKit
import DroneSimulated
import DroneTrack
import Foundation

@testable import DroneSupport

// Classes here are only ever touched on the one thread of VirtualTime. They hold every value with a
// four-wide vector, because Swift 6.2 asks for too little memory when an async function keeps one
// across an await (see Observation in the app's Mission.swift).

/// The world at one moment.
final class Moment: Sendable {
  let state: SimulationState
  init(_ state: SimulationState) { self.state = state }
}

extension SimulatedDrone {
  fileprivate func step(to time: Double) -> Moment { Moment(advance(by: time - state().now)) }
}

/// The simulated aircraft behind the app's own Drone protocol, with its video in the same stream.
final class PhoneAircraft: Drone, @unchecked Sendable {
  let profile: DroneProfile
  private let plant: SimulatedDrone
  private let time: VirtualTime
  private var events: AsyncStream<DroneEvent>.Continuation?
  private var last: Telemetry?
  private(set) var launch: Double?
  private(set) var moment: Moment

  /// Only to try the loop itself: PHONE_STILL_AIR=1 describes an aircraft that no wind moves, a
  /// millimetre larger, so a guard without the joined landing doesn't ask for proof against draughts.
  /// The simulated air stays as it is. Such a flight says nothing about safety, and its outcome says so.
  static let stillAir = ProcessInfo.processInfo.environment["PHONE_STILL_AIR"] == "1"

  private static func still(_ p: DroneProfile) -> DroneProfile {
    DroneProfile(
      model: p.model + ", still air", simulated: p.simulated, halfExtents: p.halfExtents + 0.001,
      lens: p.lens, gimbalRange: p.gimbalRange, fullStick: p.fullStick,
      flightSeconds: p.flightSeconds, proven: p.proven, cameraOffset: p.cameraOffset,
      speedCap: p.speedCap, wind: 0)
  }

  init(_ world: SimulatedWorld, _ time: VirtualTime) async {
    plant = SimulatedDrone(world: world, clock: .virtual)
    profile = Self.stillAir ? Self.still(plant.profile) : plant.profile
    self.time = time
    moment = await plant.step(to: 0)
  }

  func connect() async -> AsyncStream<DroneEvent> {
    _ = await plant.connect()
    let (stream, events) = AsyncStream<DroneEvent>.makeStream()
    self.events = events
    events.yield(.link(.ready))
    return stream
  }

  func step() async {
    moment = await plant.step(to: time.now)
    time.aircraft = moment.state.now
    report()
  }

  private func report() {
    let t = moment.state.telemetry
    guard t != last, t.receivedAt > 0 else { return }
    last = t
    events?.yield(.telemetry(t))
  }

  func show(_ unit: VideoUnit) { events?.yield(.video(unit)) }

  func disconnect() async throws { try await plant.disconnect() }
  func takeOff() async throws {
    try await plant.takeOff()
    launch = time.now
  }
  func land() async throws { try await plant.land() }
  func forceLand() async throws { try await plant.forceLand() }
  func confirmLanding() async throws { try await plant.confirmLanding() }
  func setSticks(_ sticks: Sticks) async { await plant.setSticks(sticks) }
  func setGimbal(pitch: Double) async throws { try await plant.setGimbal(pitch: pitch) }
  func setRecording(_ on: Bool) async throws { try await plant.setRecording(on) }
}

/// One picture on its way, with what the phone made of it.
final class Shot: @unchecked Sendable {
  let id: Int
  let exposure: Exposure
  let flight: Telemetry.Flight
  let link: LinkBudget
  var telemetry: Telemetry?
  var estimate: PoseEstimate?
  init(_ id: Int, _ state: SimulationState, _ link: LinkBudget) {
    (self.id, self.link) = (id, link)
    (exposure, flight) = (state.truth, state.flight)
  }
}

/// The harness's camera, coder and radio. The harness codes every picture as a key picture. Here only
/// every sixtieth is one (assumed, two seconds), and any other comes out as nothing when the app
/// left out one before it, until the next key picture. A picture is drawn and coded, still by itself,
/// only once the app looks at its pixels: it leaves out most of them, and then nobody sees them.
final class PhoneCamera: DroneDecoder, @unchecked Sendable {
  private let time: VirtualTime
  private let outdoor: Bool
  private let codec: Codec
  private var sensor: VirtualCamera
  private var seed: UInt64
  private var shots = [Shot]()
  private var count = 0
  /// Packets of a picture that is not coded yet: as many as the last one had.
  private var bytes = 12_000
  private var first = 0
  private var arrival = 0
  private static let keyEvery = 60
  /// As the drone's radio does it: what comes after a lost packet waits until it is sent again, and
  /// every picture keeps the time at which its first byte came. The time for that is assumed.
  private static let resend = 60
  private var decoded = -1
  /// Pictures that came out as nothing.
  private(set) var broken = 0
  /// The picture the app works on.
  private(set) var current: Shot?
  /// The newest picture whose order has reached the guard.
  private(set) var ordered: Shot?

  init(_ site: Site, _ time: VirtualTime, python: String, script: String) throws {
    self.time = time
    outdoor = site.world.wind != .zero
    seed = site.world.seed
    sensor = try VirtualCamera(
      seed: seed, without: ProcessInfo.processInfo.environment["SORTIE_WITHOUT"] ?? "")
    codec = try Codec("-", python, script)
  }

  /// The picture, when its first byte comes, and its whole way to the phone, both in milliseconds
  /// after `at`, the moment of the exposure. The radio keeps the order.
  func expose(_ moment: Moment, at: Int) -> (id: Int, first: Int, delay: Int) {
    let shot = Shot(count, moment.state, LinkBudget(bytes: bytes, seed: &seed))
    count += 1
    first = max(first + 1, at + shot.link.received)
    arrival = max(arrival + 1, first + (shot.link.lost > 0 ? Self.resend : 0))
    shots.append(shot)
    return (shot.id, first - at, arrival - at)
  }

  /// The id stands for the coded picture.
  func unit(_ id: Int, came: Double) -> VideoUnit {
    VideoUnit(
      codec: .hevc, receivedAt: came, keyframe: id % Self.keyEvery == 0,
      annexB: withUnsafeBytes(of: id) { Data($0) })
  }

  func decode(_ unit: VideoUnit, lens: Lens) async throws -> DecodedPicture? {
    let id = unit.annexB.withUnsafeBytes { $0.loadUnaligned(as: Int.self) }
    guard let shot = shots.first(where: { $0.id == id }) else { throw DroneFailure.unsupported }
    try await time.pause(.milliseconds(shot.link.decode))
    guard unit.keyframe || id == decoded + 1 else {
      broken += 1
      return nil
    }
    decoded = id
    let at = unit.receivedAt
    return DecodedPicture(time: at) { [self] in develop(shot, at) }
  }

  private func develop(_ shot: Shot, _ at: Double) -> CameraFrame? {
    shots.removeAll { $0.id < shot.id }
    current = shot
    do {
      let (original, _) = try sensor.expose(shot.exposure.picture(), outdoor: outdoor)
      let (size, decoded) = try codec.roundtrip(original)
      bytes = size
      var frame = decoded
      frame?.time = at
      return frame
    } catch { quit("No picture: \(error)") }
  }

  func order() { ordered = current }
  func finish() throws { try codec.finish() }
}

/// The app's tracker. It works at once, and the answer comes after the time a phone needs.
final class PhoneTracker: DroneTracking, @unchecked Sendable {
  final class Start: Sendable {
    let scan: SpinScan
    let profile: DroneProfile
    init(_ scan: SpinScan, _ profile: DroneProfile) { (self.scan, self.profile) = (scan, profile) }
  }
  final class Picture: Sendable {
    let frame: CameraFrame
    let telemetry: Telemetry?
    init(_ frame: CameraFrame, _ telemetry: Telemetry?) {
      (self.frame, self.telemetry) = (frame, telemetry)
    }
  }
  final class Answer: Sendable {
    let pose: PoseEstimate
    init(_ pose: PoseEstimate) { self.pose = pose }
  }
  private let tracker: DroneTracker
  private let camera: PhoneCamera
  private let time: VirtualTime

  init(_ camera: PhoneCamera, _ profile: DroneProfile, _ time: VirtualTime) {
    tracker = DroneTracker(cameraOffset: profile.cameraOffset)
    (self.camera, self.time) = (camera, time)
  }

  func begin(scan: SpinScan, profile: DroneProfile) async throws {
    try await tracker.begin(Start(scan, profile))
  }
  func track(_ frame: CameraFrame, telemetry: Telemetry?) async -> PoseEstimate {
    let answer = await tracker.look(Picture(frame, telemetry))
    note(answer, telemetry)
    try? await time.pause(.milliseconds(camera.current?.link.track ?? 32))
    return answer.pose
  }
  private func note(_ answer: Answer, _ telemetry: Telemetry?) {
    camera.current?.estimate = answer.pose
    camera.current?.telemetry = telemetry
  }
  func takeDepth() async -> DepthView? { await tracker.takeDepth() }
}

extension DroneTracker {
  fileprivate func begin(_ start: PhoneTracker.Start) throws {
    try begin(scan: start.scan, profile: start.profile)
  }
  fileprivate func look(_ picture: PhoneTracker.Picture) -> PhoneTracker.Answer {
    PhoneTracker.Answer(track(picture.frame, telemetry: picture.telemetry))
  }
}
