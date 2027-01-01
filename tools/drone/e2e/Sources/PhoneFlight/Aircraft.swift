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

/// The harness's camera, coder and radio. A picture is only drawn and coded once the app decodes it:
/// the app skips most of them, and then nobody ever sees them.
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
  private var arrival = 0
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

  /// Nil when a packet got lost. Otherwise the picture and its way to the phone in milliseconds.
  /// `at` is the moment of the exposure in milliseconds. The radio keeps the order.
  func expose(_ moment: Moment, at: Int) -> (id: Int, delay: Int)? {
    let shot = Shot(count, moment.state, LinkBudget(bytes: bytes, seed: &seed))
    count += 1
    guard shot.link.lost == 0 else { return nil }
    arrival = max(arrival + 1, at + shot.link.received)
    shots.append(shot)
    return (shot.id, arrival - at)
  }

  /// The id stands for the coded picture.
  func unit(_ id: Int) -> VideoUnit {
    VideoUnit(
      codec: .hevc, receivedAt: time.now, keyframe: true,
      annexB: withUnsafeBytes(of: id) { Data($0) })
  }

  func decode(_ unit: VideoUnit, lens: Lens) async throws -> CameraFrame? {
    let frame = try develop(unit)
    try await time.pause(.milliseconds(current?.link.decode ?? 8))
    return frame
  }

  private func develop(_ unit: VideoUnit) throws -> CameraFrame? {
    let id = unit.annexB.withUnsafeBytes { $0.loadUnaligned(as: Int.self) }
    shots.removeAll { $0.id < id }
    guard let shot = shots.first, shot.id == id else { throw DroneFailure.unsupported }
    current = shot
    let (original, _) = try sensor.expose(shot.exposure.picture(), outdoor: outdoor)
    let (size, decoded) = try codec.roundtrip(original)
    bytes = size
    var frame = decoded
    frame?.time = unit.receivedAt
    return frame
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
